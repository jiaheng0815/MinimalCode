# MinimalCode contributor notes

- Support Python 3.11–3.13 with `httpx2` as the only runtime dependency; keep that surface minimal and install `.[dev]` for tooling.
- Preserve plain-text terminal output and avoid TUI frameworks; ruff enforces a 88-column line length.
- Every tool that executes generated input must remain workspace-aware.
- Keep `minimalcode/{tools,sandbox,provider,highlight}/__init__.py` limited to stable `__all__` re-exports; do not add compatibility shims for internal names. Import internals from the submodule that defines them; `docs/architecture.md` records module ownership.
- Configuration JSON lives only in the config home (`defaults.json`, `models.json`, `search.json`, `settings.json`), never in the package; built-in bootstrap defaults are Python literals in `minimalcode/builtin_defaults.py`. `init` seeds editable copies into the home, and CI asserts the built wheel ships no config JSON.
- `LICENSE` is the custom MinimalCode Open License 1.0 (MCOL-1.0), declared in `pyproject.toml` as `LicenseRef-MinimalCode-1.0`; it applies from 1.14.0 onward and earlier releases stay Apache-2.0. Copying and distribution live in `LICENSE`, running the tool and Output ownership in `TERMS.md`, contributor grants in `CLA.md`, and attribution in `NOTICE`. A license change touches those files plus `pyproject.toml`, `README.md`, `docs/compatibility.md`, and `CHANGELOG.md` together; releases attach `NOTICE` and `sbom.cdx.json` from `scripts/sbom.py`.
- `python scripts/sbom.py --output sbom.cdx.json` writes the CycloneDX 1.5 SBOM; CI runs it, and `tests/test_package_surface.py` covers the SBOM and the license documents.
- Add a regression test for every tool-loop, shell-selection, session, or provider protocol change.
- When committing and pushing on this Windows development machine, route Git network operations through the local proxy `127.0.0.1:7897` (for example `git -c http.proxy=http://127.0.0.1:7897 push origin main`); direct connections to `github.com` may time out. Pass the proxy as a one-off `-c` option rather than persisting it in `.git/config`.
- Before reporting completion, run the same checks as CI (Ubuntu, Windows, and macOS 15 Intel on 3.11–3.13):
  - `python -m unittest discover -s tests -v`
  - `python -m ruff check minimalcode tests benchmarks main.py`
  - `python -m ruff format --check minimalcode tests benchmarks main.py`
  - `python benchmarks/coding_suite.py --validate-only`
  - `python -m compileall -q minimalcode tests main.py`
