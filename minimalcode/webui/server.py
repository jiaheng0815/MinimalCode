"""HTTP routes for the chat web UI.

One process, one ``WebRuntime``, and ``ThreadingHTTPServer``: no daemon, no
extra dependency. The socket is bound to loopback by default and every request
is checked against the ``Host`` and ``Origin`` headers so a page on another
origin cannot drive a tool loop that executes commands in the workspace.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import secrets
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import parse_qs, urlsplit

from ..config import ConfigError, Settings
from ..errors import MinimalCodeError
from .runtime import Busy, WebRuntime, browse_directories

# One message is text; a megabyte is far more than a prompt needs and keeps a
# local misconfiguration from turning into an unbounded allocation. Uploads have
# their own, larger ceilings because a PDF or a recording is not a prompt.
MAX_BODY_BYTES = 1 << 20
MAX_DOCUMENT_BYTES = 100 << 20
MAX_AUDIO_BYTES = 8 << 20
_STATIC_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
}
_LOOPBACK_NAMES = {"localhost"}
_ASSET_CACHE: dict[str, bytes] = {}


def _asset(name: str) -> bytes:
    data = _ASSET_CACHE.get(name)
    if data is None:
        data = (
            resources.files("minimalcode.webui").joinpath("assets", name).read_bytes()
        )
        _ASSET_CACHE[name] = data
    return data


def _host_only(value: str) -> str | None:
    text = value.strip()
    try:
        parsed = urlsplit(text if "://" in text else "//" + text)
        return parsed.hostname
    except ValueError:
        return None


def _authority(value: str) -> tuple[str, str] | None:
    """Return ``(hostname, port)`` for a ``Host`` or ``Origin`` header.

    The port matters as much as the name: a page served by another app on
    loopback (``http://127.0.0.1:3000``) is a different origin, and it must not
    reach a server that can run commands in the workspace. A missing port is
    filled in from the scheme so an ``http://host`` origin still matches
    ``Host: host:80``.
    """
    text = value.strip()
    if not text:
        return None
    try:
        parsed = urlsplit(text if "://" in text else "//" + text)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if not hostname:
        return None
    if port is None:
        port = 443 if parsed.scheme in {"https", "wss"} else 80
    return hostname.lower(), str(port)


def _is_loopback(host: str | None) -> bool:
    if host is None:
        return False
    if host.lower() in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _resolve_auth_token(auth_token: str | None, bind_host: str) -> str | None:
    if auth_token is not None:
        if not isinstance(auth_token, str) or not auth_token.strip():
            raise ConfigError("authentication token must be a non-blank string")
        return auth_token
    if _is_loopback(bind_host):
        return None
    return secrets.token_urlsafe(32)


class _EventStream:
    """Write server-sent events, and stop quietly once the browser leaves."""

    def __init__(self, handler: BaseHTTPRequestHandler) -> None:
        self.handler = handler
        self.closed = False

    def send(self, event: str, data: dict[str, Any]) -> None:
        if self.closed:
            return
        try:
            payload = json.dumps(data, ensure_ascii=False)
        except (TypeError, ValueError, RecursionError):
            event = "error"
            payload = json.dumps(
                {"message": "the turn produced an event that could not be encoded"}
            )
        frame = f"event: {event}\ndata: {payload}\n\n".encode(
            "utf-8", errors="backslashreplace"
        )
        try:
            self.handler.wfile.write(frame)
            self.handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            # The turn keeps running; it just has nobody left to tell.
            self.closed = True


class WebHandler(BaseHTTPRequestHandler):
    server_version = "MinimalCode"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def log_message(self, format: str, *args: Any) -> None:
        """Stay quiet: the page is the interface, not the console."""

    @property
    def runtime(self) -> WebRuntime:
        return self.server.runtime

    # -- routing ----------------------------------------------------------

    def _dispatch(self, method: str) -> None:
        # The handler instance is reused for every request on a keep-alive
        # connection, so this flag has to start clean: a stale `True` made the
        # second response on one socket close silently instead of being written.
        self._headers_sent = False
        path = urlsplit(self.path).path
        try:
            if path.startswith("/api/") and not self._authenticated():
                # The body has not been read. Closing prevents it from being
                # interpreted as another request on this keep-alive socket, but
                # Windows can reset the connection before the client reads the
                # response when unread bytes remain. Drain ordinary API bodies
                # first; an oversized body is left for the socket close.
                self._discard_rejected_body()
                self.close_connection = True
                self._json(
                    HTTPStatus.UNAUTHORIZED, {"error": "authentication required"}
                )
                return
            if not self._request_allowed():
                self._discard_rejected_body()
                self.close_connection = True
                self._json(HTTPStatus.FORBIDDEN, {"error": "cross-origin request"})
                return
            if method == "GET":
                self._route_get(path)
            else:
                self._route_post(path)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Busy as exc:
            self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
        except (
            ConfigError,
            MinimalCodeError,
            TypeError,
            ValueError,
            OSError,
        ) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - every request gets a response
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": f"{type(exc).__name__}: {exc}"},
            )

    def _route_get(self, path: str) -> None:
        if path in {"/", "/index.html"}:
            self._bytes(_asset("index.html"), _STATIC_TYPES["index.html"])
            return
        if path == "/app.css":
            self._bytes(_asset("app.css"), _STATIC_TYPES["app.css"])
            return
        if path == "/app.js":
            self._bytes(_asset("app.js"), _STATIC_TYPES["app.js"])
            return
        if path == "/api/state":
            self._json(HTTPStatus.OK, self.runtime.describe())
            return
        if path == "/api/history":
            self._json(HTTPStatus.OK, self.runtime.history())
            return
        if path == "/api/sessions":
            self._json(
                HTTPStatus.OK,
                {
                    "sessions": self.runtime.sessions(),
                    "folders": self.runtime.folders(),
                },
            )
            return
        if path == "/api/browse":
            query = parse_qs(urlsplit(self.path).query)
            raw = (query.get("path") or [""])[0]
            self._json(HTTPStatus.OK, browse_directories(raw))
            return
        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": f"no such path: {path}"})

    def _route_post(self, path: str) -> None:
        if path == "/api/chat":
            self._chat()
            return
        if path in {"/api/attach", "/api/ocr", "/api/transcribe"}:
            # Raw bytes, not JSON: a PDF is far past the JSON body limit.
            self._upload(path)
            return
        body = self._read_json()
        if path == "/api/speech":
            self._speech(body)
            return
        if path == "/api/settings":
            self._json(HTTPStatus.OK, self.runtime.apply_settings(body))
            return
        if path == "/api/model-info":
            self._json(HTTPStatus.OK, self.runtime.inspect_model(body))
            return
        if path == "/api/detach":
            self._json(HTTPStatus.OK, self.runtime.detach_document(body.get("file_id")))
            return
        if path == "/api/web-search":
            # Drives the model-side 联网 tools (deepseek_web_search /
            # deepseek_read_url); the standalone Search API stays opt-in.
            self._json(HTTPStatus.OK, self.runtime.set_web_search(body.get("enabled")))
            return
        if path == "/api/safety":
            self._json(HTTPStatus.OK, self.runtime.set_safety(body.get("enabled")))
            return
        if path == "/api/session":
            self._json(HTTPStatus.OK, self.runtime.open_session(body.get("id")))
            return
        if path == "/api/session/delete":
            self._json(HTTPStatus.OK, self.runtime.delete_session(body.get("id")))
            return
        if path == "/api/session/folder":
            self._json(
                HTTPStatus.OK,
                self.runtime.assign_folder(body.get("id"), body.get("folder")),
            )
            return
        if path == "/api/folder":
            identifier = body.get("id")
            if identifier:
                payload = self.runtime.rename_folder(identifier, body.get("name"))
            else:
                payload = self.runtime.create_folder(body.get("name"))
            self._json(HTTPStatus.OK, payload)
            return
        if path == "/api/folder/delete":
            self._json(HTTPStatus.OK, self.runtime.delete_folder(body.get("id")))
            return
        if path == "/api/thinking":
            self._json(HTTPStatus.OK, self.runtime.set_thinking(body.get("enabled")))
            return
        if path == "/api/workspace":
            self._json(HTTPStatus.OK, self.runtime.set_workspace(body.get("path")))
            return
        if path == "/api/new":
            self._json(HTTPStatus.OK, self.runtime.new_session())
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": f"no such path: {path}"})

    # -- uploads ----------------------------------------------------------

    def _upload(self, path: str) -> None:
        """Read one raw upload and hand it to the runtime that owns the API."""
        query = parse_qs(urlsplit(self.path).query)
        name = (query.get("name") or [""])[0].strip()
        purpose = (query.get("purpose") or [""])[0].strip() or None
        # The name becomes the multipart filename, so a path from the browser
        # must not reach it: only the last component is kept.
        name = name.replace("\\", "/").rsplit("/", 1)[-1]
        if not name:
            raise ValueError("filename is required")
        limit = MAX_AUDIO_BYTES if path == "/api/transcribe" else MAX_DOCUMENT_BYTES
        data = self._read_upload(limit)
        if path == "/api/attach":
            payload = self.runtime.attach_document(name, data, purpose)
        elif path == "/api/ocr":
            payload = self.runtime.recognize_text(name, data, purpose)
        else:
            payload = self.runtime.transcribe(name, data)
        self._json(HTTPStatus.OK, payload)

    def _speech(self, body: dict[str, Any]) -> None:
        """Synthesize one answer and return the audio itself."""
        result = self.runtime.speak(body.get("text"))
        audio = result.get("audio")
        if not isinstance(audio, (bytes, bytearray)) or not audio:
            raise ValueError("speech synthesis returned no audio")
        content_type = "audio/wav" if result.get("format") == "wav" else "audio/L16"
        self._bytes(bytes(audio), content_type)

    # -- requests ---------------------------------------------------------

    def _chat(self) -> None:
        body = self._read_json()
        message = body.get("message")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message is required")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        # The stream ends when the turn ends, so the body is delimited by the
        # connection closing rather than by a length the server cannot know.
        self.send_header("Connection", "close")
        self.end_headers()
        self._headers_sent = True
        self.close_connection = True
        stream = _EventStream(self)
        try:
            self.runtime.chat(message, stream.send)
        except (
            Busy,
            ConfigError,
            MinimalCodeError,
            TypeError,
            ValueError,
            OSError,
        ) as exc:
            # The status line is already on the wire, so a refused turn has to
            # arrive as an event instead of an HTTP error the page would drop.
            stream.send("error", {"message": str(exc)})

    def _authenticated(self) -> bool:
        token = self.server.auth_token
        if token is None:
            return True
        supplied = self.headers.get("X-MinimalCode-Token")
        if supplied is None:
            return False
        return hmac.compare_digest(
            supplied.encode("utf-8"), self.server._auth_token_bytes
        )

    def _discard_rejected_body(self) -> None:
        """Read a bounded rejected body so closing cannot discard the reply."""
        raw_length = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_length)
        except ValueError:
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            return
        try:
            self.rfile.read(length)
        except (OSError, ValueError):
            return

    def _request_allowed(self) -> bool:
        """Refuse anything that is not this page talking to this server."""
        host = self.headers.get("Host", "")
        hostname = _host_only(host) if host else None
        bind = getattr(self.server, "bind_host", "127.0.0.1")
        # A DNS-rebinding page reaches loopback with its own name in ``Host``.
        if (
            host
            and not _is_loopback(hostname)
            and bind not in {"0.0.0.0", "::", ""}
            and hostname != bind.lower()
        ):
            return False
        origin = self.headers.get("Origin")
        if not origin:
            return True
        if origin.strip() == "null":
            return False
        # Same origin means the same host *and* the same port. Accepting any
        # loopback origin would let another local app (a dev server on :3000, a
        # page with an XSS hole) post to /api/chat and run shell commands here.
        target = _authority(host)
        return target is not None and _authority(origin) == target

    def _read_upload(self, limit: int) -> bytes:
        """Read one raw request body, refusing anything past ``limit``."""
        raw_length = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length <= 0:
            raise ValueError("request body is required")
        if length > limit:
            # The unread body would be parsed as the next request on this
            # keep-alive connection, so the refusal closes it.
            self.close_connection = True
            raise ValueError(f"upload is too large: {length} bytes exceeds {limit}")
        data = self.rfile.read(length)
        if len(data) != length:
            raise ValueError("upload was truncated")
        return data

    def _read_json(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            # The unread body would otherwise be parsed as the next request on
            # this keep-alive connection, so the refusal closes it.
            self.close_connection = True
            raise ValueError("request body is too large")
        if length == 0:
            return {}
        text = self.rfile.read(length).decode("utf-8", "replace")
        try:
            payload = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"invalid JSON body: {exc}") from exc
        if not isinstance(payload, dict):
            raise TypeError("request body must be a JSON object")
        return payload

    # -- responses --------------------------------------------------------

    def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        try:
            body = json.dumps(payload, ensure_ascii=False).encode(
                "utf-8", errors="backslashreplace"
            )
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(f"response is not serializable: {exc}") from exc
        self._bytes(body, "application/json; charset=utf-8", status)

    def _bytes(
        self,
        body: bytes,
        content_type: str,
        status: HTTPStatus = HTTPStatus.OK,
    ) -> None:
        if getattr(self, "_headers_sent", False):
            # Headers are already on the wire; closing is all that is left.
            self.close_connection = True
            return
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self._headers_sent = True
        if self.command != "HEAD":
            self.wfile.write(body)


class WebServer(ThreadingHTTPServer):
    """Threaded HTTP server that owns one runtime and bounded request slots."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        runtime: WebRuntime,
        *,
        bind_host: str,
        auth_token: str | None = None,
        max_requests: int = 16,
    ) -> None:
        if (
            isinstance(max_requests, bool)
            or not isinstance(max_requests, int)
            or max_requests <= 0
        ):
            raise ConfigError("max_requests must be a positive integer")
        self.runtime = runtime
        self.bind_host = bind_host
        self.auth_token = _resolve_auth_token(auth_token, bind_host)
        self._auth_token_bytes = (
            self.auth_token.encode("utf-8") if self.auth_token is not None else None
        )
        self.max_requests = max_requests
        self._request_slots = threading.BoundedSemaphore(max_requests)
        super().__init__(address, WebHandler)

    def process_request(self, request: Any, client_address: tuple[str, int]) -> None:
        if not self._request_slots.acquire(blocking=False):
            self._reject_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_slots.release()
            raise

    def process_request_thread(
        self, request: Any, client_address: tuple[str, int]
    ) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()

    def _reject_request(self, request: Any) -> None:
        """Refuse overflow in the accept thread without starting a handler."""
        body = b'{"error":"too many active requests"}'
        response = (
            "HTTP/1.1 503 Service Unavailable\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n"
            "Cache-Control: no-store\r\n"
            "\r\n"
        ).encode("ascii") + body
        try:
            # This reply is tiny, but a peer that never reads must not hold the
            # accept loop indefinitely.
            request.settimeout(1.0)
            request.sendall(response)
        except OSError:
            pass
        finally:
            self.shutdown_request(request)


def create_server(
    runtime: WebRuntime,
    host: str = "127.0.0.1",
    port: int = 8090,
    *,
    auth_token: str | None = None,
    max_requests: int = 16,
) -> WebServer:
    """Bind the web UI server without starting it (tests drive it directly)."""
    if not 0 <= port <= 65535:
        raise ConfigError(f"invalid port: {port}")
    try:
        return WebServer(
            (host, port),
            runtime,
            bind_host=host,
            auth_token=auth_token,
            max_requests=max_requests,
        )
    except OSError as exc:
        raise ConfigError(f"cannot listen on {host}:{port}: {exc}") from exc


def _display_url(host: str, port: int) -> str:
    shown = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
    return f"http://{shown}:{port}/"


def serve(
    settings: Settings,
    workspace: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8090,
    auth_token: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    thinking: str | None = None,
    read_only: bool = False,
    save_session: bool = True,
    output: TextIO | None = None,
) -> int:
    """Run the chat web UI until Ctrl-C, then release every provider handle."""
    stream = sys.stdout if output is None else output
    runtime = WebRuntime(
        settings,
        workspace,
        provider=provider,
        model=model,
        thinking=thinking,
        read_only=read_only,
        save_session=save_session,
    )
    try:
        server = create_server(runtime, host, port, auth_token=auth_token)
    except ConfigError:
        runtime.close()
        raise
    state = runtime.describe()
    auth_notice = ""
    if server.auth_token is not None:
        auth_notice = (
            f"\nAuthentication token (required for API access): {server.auth_token}\n"
            "Append it to the page URL fragment as #token=<token>."
        )
    print(
        f"MinimalCode web UI: {_display_url(host, server.server_address[1])}\n"
        f"workspace: {state['workspace']}\n"
        f"provider: {state['provider']} ({state['protocol']}) model: {state['model']}"
        f"{auth_notice}",
        file=stream,
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print(file=stream)
    finally:
        server.server_close()
        runtime.close()
    return 0


__all__ = ["WebHandler", "WebServer", "create_server", "serve"]
