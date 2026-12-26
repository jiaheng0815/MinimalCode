"""Generate a CycloneDX 1.5 SBOM for MinimalCode.

Usage: ``python scripts/sbom.py [--output PATH]``

The SBOM lists the Work itself and the installed runtime dependencies
declared in ``pyproject.toml``. Versions come from the installed package
metadata, so the SBOM describes what ``pip wheel`` builds from the same
checkout. Output is deterministic: components are sorted and no timestamp
is written, so two builds of the same tree produce the same file.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*")
_SPDX_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+-]*$")


def _project() -> dict[str, Any]:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)["project"]


def _package_version() -> str:
    """Read ``__version__`` without importing the package."""
    init = ROOT / "minimalcode" / "__init__.py"
    tree = ast.parse(init.read_text(encoding="utf-8"), filename=str(init))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__version__"
            for target in node.targets
        ):
            value = ast.literal_eval(node.value)
            if isinstance(value, str):
                return value
    raise SystemExit(f"{init}: __version__ not found")


def _dependency_names(project: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for spec in project.get("dependencies", []):
        match = _NAME_PATTERN.match(spec.strip())
        if match:
            names.append(match.group(0))
    return sorted(set(names))


def _license_of(distribution: metadata.PackageMetadata) -> list[dict[str, Any]]:
    expression = distribution.get("License-Expression")
    if expression:
        return [{"expression": expression.strip()}]
    raw = (distribution.get("License") or "").strip()
    if raw and len(raw) <= 80 and "\n" not in raw:
        if _SPDX_ID.match(raw):
            return [{"license": {"id": raw}}]
        return [{"license": {"name": raw}}]
    prefix = "License :: OSI Approved :: "
    for classifier in distribution.get_all("Classifier") or []:
        if classifier.startswith(prefix):
            name = classifier[len(prefix) :].strip()
            if name:
                return [{"license": {"name": name}}]
    return []


def build() -> dict[str, Any]:
    project = _project()
    name = str(project["name"])
    version = _package_version()
    license_id = str(project.get("license", "LicenseRef-MinimalCode-1.0"))
    root_ref = f"pkg:pypi/{name}@{version}"

    components: list[dict[str, Any]] = []
    depends_on: list[str] = []
    for dependency in _dependency_names(project):
        try:
            dist = metadata.distribution(dependency)
        except metadata.PackageNotFoundError:
            continue
        ref = f"pkg:pypi/{dependency.lower()}@{dist.version}"
        component: dict[str, Any] = {
            "type": "library",
            "bom-ref": ref,
            "name": dependency,
            "version": dist.version,
            "purl": ref,
            "scope": "required",
        }
        licenses = _license_of(dist.metadata)
        if licenses:
            component["licenses"] = licenses
        components.append(component)
        depends_on.append(ref)

    components.sort(key=lambda item: item["name"].lower())
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "tools": {
                "components": [
                    {
                        "type": "application",
                        "name": "minimalcode-sbom",
                        "version": version,
                    }
                ]
            },
            "component": {
                "type": "application",
                "bom-ref": root_ref,
                "name": name,
                "version": version,
                "purl": root_ref,
                "licenses": [{"expression": license_id}],
            },
        },
        "components": components,
        "dependencies": [
            {"ref": root_ref, "dependsOn": depends_on},
            *({"ref": ref, "dependsOn": []} for ref in depends_on),
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="minimalcode-sbom")
    parser.add_argument("--output", default="sbom.cdx.json")
    args = parser.parse_args(argv)
    payload = build()
    output = Path(args.output)
    output.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    root = payload["metadata"]["component"]
    print(
        f"wrote {output} ({root['name']} {root['version']}, "
        f"{len(payload['components'])} components)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
