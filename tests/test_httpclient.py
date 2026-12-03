"""Regression tests for the shared HTTP policy.

The bug these lock in: every client used to inherit environment proxies, so a
local provider (`http://127.0.0.1:...`) was routed through whatever proxy the
machine had configured. With Clash or a corporate proxy running, every local
request became a 502; with the proxy stopped, the connection was refused. The
end-to-end tests only passed on CI because CI has no proxy.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import httpx2

from minimalcode.errors import ToolError
from minimalcode.httpclient import (
    build_client,
    build_headers,
    connection_backoff,
    is_loopback_url,
    join_url_path,
    post_json,
    resolve_trust_env,
)


class _JsonHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        body = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args) -> None:
        return


class _ScriptedResponse:
    def __init__(
        self,
        chunks=(),
        *,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        error: BaseException | None = None,
    ):
        self.status_code = status_code
        self.headers = headers or {}
        self.chunks = chunks
        self.error = error
        self.closed = False
        self.chunk_sizes: list[int] = []

    def iter_bytes(self, chunk_size: int):
        self.chunk_sizes.append(chunk_size)
        yield from self.chunks
        if self.error is not None:
            raise self.error

    def close(self) -> None:
        self.closed = True


class _ScriptedClient:
    def __init__(self, outcomes, *, build_error: BaseException | None = None):
        self.outcomes = list(outcomes)
        self.build_error = build_error
        self.sent = 0
        self.stream_flags: list[bool] = []

    def build_request(self, method, url, **kwargs):
        if self.build_error is not None:
            raise self.build_error
        return {"method": method, "url": url, **kwargs}

    def send(self, request, *, stream: bool):
        self.sent += 1
        self.stream_flags.append(stream)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class LoopbackDetectionTests(unittest.TestCase):
    def test_loopback_and_private_spellings(self) -> None:
        for url in (
            "http://127.0.0.1:11434/v1",
            "http://127.1:11434/v1",
            "http://2130706433:11434/v1",
            "http://localhost/v1",
            "http://localhost.:11434/v1",
            "https://app.localhost/v1",
            "http://[::1]:8080/v1",
            "http://0.0.0.0:11434/v1",
        ):
            with self.subTest(url=url):
                self.assertTrue(is_loopback_url(url))
        for url in (
            "https://api.deepseek.com/v1",
            "http://192.168.1.10:8080/v1",
            "not a url",
        ):
            with self.subTest(url=url):
                self.assertFalse(is_loopback_url(url))

    def test_socket_numeric_loopback_forms_bypass_proxies_without_dns(self) -> None:
        hosts = ["127.1", "2130706433"]
        try:
            socket.inet_aton("0x7f000001")
        except OSError:
            pass
        else:
            hosts.append("0x7f000001")
        with mock.patch(
            "socket.getaddrinfo", side_effect=AssertionError("DNS must not be used")
        ):
            for host in hosts:
                with self.subTest(host=host):
                    url = f"http://{host}:11434/v1"
                    self.assertTrue(is_loopback_url(url))
                    self.assertFalse(
                        resolve_trust_env(url, transport=None, configured=None)
                    )

    def test_join_url_path_keeps_a_query_string(self) -> None:
        self.assertEqual(
            join_url_path("https://example.test/v1?api-version=2", "chat/completions"),
            "https://example.test/v1/chat/completions?api-version=2",
        )
        self.assertEqual(
            join_url_path("https://example.test/v1/", "chat/completions"),
            "https://example.test/v1/chat/completions",
        )

    def test_env_proxies_apply_only_to_remote_targets(self) -> None:
        self.assertFalse(
            resolve_trust_env(
                "http://127.0.0.1:1234/v1", transport=None, configured=None
            )
        )
        self.assertTrue(
            resolve_trust_env(
                "https://api.deepseek.com/v1", transport=None, configured=None
            )
        )
        # An injected transport must not be shadowed by proxy mounts.
        transport = httpx2.MockTransport(lambda request: httpx2.Response(200))
        self.assertFalse(
            resolve_trust_env(
                "https://api.deepseek.com/v1", transport=transport, configured=None
            )
        )
        # An explicit setting always wins.
        self.assertTrue(
            resolve_trust_env(
                "http://127.0.0.1:1234/v1", transport=None, configured=True
            )
        )

    def test_loopback_request_ignores_a_dead_environment_proxy(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _JsonHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/v1/chat"
            # Port 9 (discard) is closed on every supported platform, so any
            # request routed through this proxy fails instead of succeeding.
            env = {
                "HTTP_PROXY": "http://127.0.0.1:9",
                "HTTPS_PROXY": "http://127.0.0.1:9",
                "ALL_PROXY": "http://127.0.0.1:9",
            }
            with mock.patch.dict(os.environ, env):
                client = build_client(
                    base_url=url, headers=build_headers(None, None), timeout=5
                )
                try:
                    response = client.post(url, json={"ping": True})
                finally:
                    client.close()
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["ok"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class RetryPolicyTests(unittest.TestCase):
    def test_json_clients_do_not_follow_redirects(self) -> None:
        seen: list[str] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(request.url.path)
            if request.url.path.endswith("/redirect"):
                return httpx2.Response(
                    307, headers={"Location": "https://evil.test/final"}
                )
            return httpx2.Response(200, json={"ok": True})

        client = build_client(
            base_url="https://provider.test/v1",
            headers={"x-api-key": "secret"},
            timeout=5,
            transport=httpx2.MockTransport(handler),
        )
        try:
            self.assertFalse(client.follow_redirects)
            response = client.post("https://provider.test/v1/redirect", json={"x": 1})
            self.assertEqual(response.status_code, 307)
        finally:
            client.close()
        self.assertEqual(seen, ["/v1/redirect"])

    def test_backoff_is_capped(self) -> None:
        self.assertEqual(connection_backoff(0), 0.5)
        self.assertEqual(connection_backoff(1), 1.0)
        self.assertEqual(connection_backoff(2), 2.0)
        self.assertEqual(connection_backoff(5), 8.0)
        self.assertEqual(connection_backoff(20), 8.0)

    def test_status_retry_that_consumes_the_budget_reports_the_status(self) -> None:
        client = build_client(
            base_url="https://provider.test/v1",
            headers={"x-api-key": "secret"},
            timeout=5,
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(429, headers={"Retry-After": "5"})
            ),
        )
        clock = [0.0]

        def monotonic() -> float:
            return clock[0]

        def sleep(seconds: float) -> None:
            clock[0] += seconds

        try:
            with (
                mock.patch(
                    "minimalcode.httpclient.time.monotonic", side_effect=monotonic
                ),
                mock.patch("minimalcode.httpclient.time.sleep", side_effect=sleep),
                self.assertRaisesRegex(ToolError, "HTTP 429"),
            ):
                post_json(
                    client,
                    "https://provider.test/v1/tools",
                    {},
                    label="web",
                    timeout=1,
                    deadline=1,
                )
        finally:
            client.close()

    def test_partial_body_disconnect_causes_exactly_one_attempt(self) -> None:
        response = _ScriptedResponse(
            [b'{"ok":'],
            error=httpx2.RemoteProtocolError("connection dropped mid-body"),
        )
        client = _ScriptedClient([response])
        with self.assertRaisesRegex(ToolError, "response read failed"):
            post_json(
                client,
                "https://provider.test/v1/tools",
                {},
                label="web",
                timeout=5,
            )
        self.assertEqual(client.sent, 1)
        self.assertEqual(client.stream_flags, [True])
        self.assertEqual(response.chunk_sizes, [64 * 1024])
        self.assertTrue(response.closed)

    def test_disconnect_before_headers_is_retried(self) -> None:
        client = _ScriptedClient(
            [
                httpx2.RemoteProtocolError("disconnected before headers"),
                _ScriptedResponse([b'{"ok":true}']),
            ]
        )
        with mock.patch("minimalcode.httpclient.time.sleep") as sleep:
            result = post_json(
                client,
                "https://provider.test/v1/tools",
                {},
                label="web",
                timeout=5,
            )
        self.assertEqual(result, {"ok": True})
        self.assertEqual(client.sent, 2)
        sleep.assert_called_once()

    def test_oversized_json_body_stops_at_the_cap_and_closes(self) -> None:
        response = _ScriptedResponse([b"1234", b"5"])
        client = _ScriptedClient([response])
        with (
            mock.patch("minimalcode.httpclient._MAX_JSON_RESPONSE_BYTES", 4),
            self.assertRaisesRegex(ToolError, "4-byte body limit"),
        ):
            post_json(
                client,
                "https://provider.test/v1/tools",
                {},
                label="web",
                timeout=5,
            )
        self.assertEqual(client.sent, 1)
        self.assertTrue(response.closed)

    def test_trickled_json_body_stops_at_the_absolute_deadline(self) -> None:
        clock = [0.0]

        def chunks():
            yield b"{"
            clock[0] = 2.0
            yield b"}"

        response = _ScriptedResponse(chunks())
        client = _ScriptedClient([response])
        with (
            mock.patch(
                "minimalcode.httpclient.time.monotonic",
                side_effect=lambda: clock[0],
            ),
            self.assertRaisesRegex(ToolError, "absolute deadline"),
        ):
            post_json(
                client,
                "https://provider.test/v1/tools",
                {},
                label="web",
                timeout=1,
                deadline=1.0,
            )
        self.assertEqual(client.sent, 1)
        self.assertTrue(response.closed)

    def test_oversized_error_body_uses_the_small_cap(self) -> None:
        response = _ScriptedResponse([b"1234", b"5"], status_code=500)
        client = _ScriptedClient([response])
        with (
            mock.patch("minimalcode.httpclient._MAX_ERROR_RESPONSE_BYTES", 4),
            self.assertRaisesRegex(ToolError, "4-byte body limit"),
        ):
            post_json(
                client,
                "https://provider.test/v1/tools",
                {},
                label="web",
                timeout=5,
            )
        self.assertEqual(client.sent, 1)
        self.assertTrue(response.closed)

    def test_request_serialization_failures_are_tool_errors(self) -> None:
        for error in (
            RecursionError("too deep"),
            TypeError("not JSON serializable"),
            ValueError("circular reference"),
        ):
            with self.subTest(error=type(error).__name__):
                client = _ScriptedClient([], build_error=error)
                with self.assertRaisesRegex(ToolError, "serialization failed"):
                    post_json(
                        client,
                        "https://provider.test/v1/tools",
                        {},
                        label="web",
                        timeout=5,
                    )
                self.assertEqual(client.sent, 0)

    def test_expired_budget_reports_a_timeout_instead_of_attempt_zero(self) -> None:
        # The loop broke before the first attempt, so the final message
        # interpolated `last_error` as the literal string "None".
        client = build_client(
            base_url="https://provider.test/v1",
            headers={"x-api-key": "secret"},
            timeout=5,
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(200, json={"ok": True})
            ),
        )
        try:
            with self.assertRaises(ToolError) as context:
                post_json(
                    client,
                    "https://provider.test/v1/tools",
                    {},
                    label="web",
                    timeout=5,
                    deadline=0.0,
                )
        finally:
            client.close()
        message = str(context.exception)
        self.assertIn("timed out before the first attempt", message)
        self.assertNotIn("None", message)


if __name__ == "__main__":
    unittest.main()
