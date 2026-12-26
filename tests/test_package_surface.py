"""Regression tests for the 0.7.0 package surface.

The package split kept the pre-split module-level names as temporary warning
shims; 0.7.0 ships without them. These tests lock the stable ``__all__`` surface
in place and make sure a shim cannot be reintroduced silently.
"""

from __future__ import annotations

import importlib
import importlib.util
import tomllib
import unittest
import warnings
from importlib import metadata
from pathlib import Path
from typing import Any

from minimalcode import __version__

# Names that lived on the four single modules before the package split. They are
# not re-exported anymore; each one now belongs to a submodule.
REMOVED_NAMES = {
    "minimalcode.tools": (
        "IGNORED_DIRECTORIES",
        "IGNORED_GLOBS",
        "Path",
        "_inline_python_grep",
        "_parse_python_grep",
        "_run_bounded_command",
        "_run_python_grep",
        "_smart_case_ignore",
        "run_shell",
        "shutil",
    ),
    "minimalcode.sandbox": (
        "_Capture",
        "_auto_backend",
        "_child_env",
        "_decode_output",
        "_docker_user",
        "_execute",
        "_finish_capture",
        "_host_allowed",
        "_is_within",
        "_join_readers",
        "_number",
        "_posix_limits",
        "_pump",
        "_resource_limiter",
        "_set_limit",
        "_string_tuple",
        "_terminate_tree",
        "shutil",
    ),
    "minimalcode.provider": (
        "_connection_backoff",
        "_content_text",
        "_decode_json_body",
        "_is_event_stream",
        "_normalize_usage",
        "_stream_event_error",
        "_tool_arguments",
        "time",
    ),
    "minimalcode.highlight": (
        "_PALETTES",
        "_enable_windows_ansi",
        "_supports_color",
    ),
}

STABLE_PACKAGES = (
    *REMOVED_NAMES,
    "minimalcode.computer_use",
    "minimalcode.mcp",
)

RUNTIME_ASSETS = {
    "minimalcode/computer_use/windows_uia.ps1",
}

LICENSE_DOCUMENTS = ("LICENSE", "NOTICE", "TERMS.md", "CLA.md")


def _load_sbom_module() -> Any:
    path = Path(__file__).resolve().parents[1] / "scripts" / "sbom.py"
    spec = importlib.util.spec_from_file_location("minimalcode_sbom", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PackageSurfaceTests(unittest.TestCase):
    def test_public_names_are_importable(self) -> None:
        for package in STABLE_PACKAGES:
            with self.subTest(package=package):
                module = importlib.import_module(package)
                self.assertTrue(module.__all__)
                for name in module.__all__:
                    self.assertTrue(
                        hasattr(module, name), f"{package}.{name} is missing"
                    )

    def test_pre_split_names_are_not_re_exported(self) -> None:
        for package, names in REMOVED_NAMES.items():
            module = importlib.import_module(package)
            for name in names:
                with (
                    self.subTest(package=package, name=name),
                    self.assertRaises(AttributeError),
                ):
                    getattr(module, name)

    def test_unknown_attributes_use_normal_attribute_errors(self) -> None:
        for package in STABLE_PACKAGES:
            with (
                self.subTest(package=package),
                self.assertRaises(AttributeError),
            ):
                module = importlib.import_module(package)
                missing = "not_a_real_attribute"
                getattr(module, missing)

    def test_package_imports_do_not_emit_deprecation_warnings(self) -> None:
        for package in STABLE_PACKAGES:
            with (
                self.subTest(package=package),
                warnings.catch_warnings(record=True) as caught,
            ):
                warnings.simplefilter("always")
                importlib.reload(importlib.import_module(package))
                deprecations = [
                    item
                    for item in caught
                    if issubclass(item.category, DeprecationWarning)
                ]
                self.assertEqual(deprecations, [])

    def test_declared_package_data_exists(self) -> None:
        root = Path(__file__).resolve().parents[1]
        with (root / "pyproject.toml").open("rb") as pyproject_file:
            pyproject = tomllib.load(pyproject_file)
        patterns = pyproject["tool"]["setuptools"]["package-data"]["minimalcode"]
        declared_assets = {
            path.relative_to(root).as_posix()
            for pattern in patterns
            for path in root.glob(f"minimalcode/{pattern}")
            if path.is_file()
        }
        self.assertEqual(
            set(RUNTIME_ASSETS) - declared_assets,
            set(),
            "Required runtime assets must be declared and exist on disk",
        )

    def test_config_json_lives_in_the_home_not_the_package(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for name in ("defaults.json", "models.json", "search.json"):
            self.assertFalse((root / "minimalcode" / name).exists(), name)


class LicenseDocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(__file__).resolve().parents[1]
        self.license = (self.root / "LICENSE").read_text(encoding="utf-8")

    def test_pyproject_declares_the_custom_license_and_ships_the_documents(
        self,
    ) -> None:
        with (self.root / "pyproject.toml").open("rb") as pyproject_file:
            project = tomllib.load(pyproject_file)["project"]
        self.assertEqual(project["license"], "LicenseRef-MinimalCode-1.0")
        self.assertEqual(
            set(project["license-files"]),
            set(LICENSE_DOCUMENTS),
        )
        for name in LICENSE_DOCUMENTS:
            path = self.root / name
            self.assertTrue(path.is_file(), name)
            self.assertGreater(path.stat().st_size, 0, name)

    def test_attribution_is_a_condition_of_the_grant(self) -> None:
        self.assertIn("MinimalCode Open License", self.license)
        self.assertIn("4. Conditions of the License Grant.", self.license)
        self.assertIn("conditions of the grant, not", self.license)
        self.assertIn("ends automatically at the moment of the failure", self.license)
        self.assertIn("Section 9 states when", self.license)

    def test_serious_failures_cannot_be_cured_on_their_own(self) -> None:
        self.assertIn("9. Term, Termination, and Reinstatement.", self.license)
        self.assertIn("Serious Failures.", self.license)
        self.assertIn("written reinstatement signed", self.license)
        self.assertIn(
            "removing, altering, or concealing any License Notice", self.license
        )

    def test_remedies_governing_law_and_severability_are_present(self) -> None:
        self.assertIn("10. Remedies.", self.license)
        self.assertIn("notarization and", self.license)
        self.assertIn("People's Republic", self.license)
        self.assertIn("of China, without regard", self.license)
        self.assertIn("14. Versions and Applicability.", self.license)
        self.assertIn("Apache License, Version 2.0", self.license)

    def test_statutory_liability_survives_the_disclaimers(self) -> None:
        self.assertIn("intentional misconduct, gross negligence", self.license)
        self.assertIn("death or personal", self.license)

    def test_endorsement_and_terms_are_split_out_of_the_license(self) -> None:
        self.assertIn("5. No Endorsement.", self.license)
        self.assertIn("unfair\n      competition and false advertising", self.license)
        self.assertIn("TERMS.md", self.license)
        self.assertIn("CLA.md", self.license)
        terms = (self.root / "TERMS.md").read_text(encoding="utf-8")
        for phrase in (
            "Output belongs to you",
            "Provider Services",
            "your responsibility",
        ):
            self.assertIn(phrase, terms)
        self.assertNotIn("Output is Yours", self.license)
        cla = (self.root / "CLA.md").read_text(encoding="utf-8")
        self.assertIn("3. Enforcement right", cla)
        self.assertIn("You keep the copyright", cla)


class SbomTests(unittest.TestCase):
    def test_sbom_lists_the_project_and_its_runtime_dependency(self) -> None:
        bom = _load_sbom_module().build()
        self.assertEqual(bom["bomFormat"], "CycloneDX")
        self.assertEqual(bom["specVersion"], "1.5")
        root = bom["metadata"]["component"]
        self.assertEqual(root["name"], "minimalcode")
        self.assertEqual(root["version"], __version__)
        self.assertEqual(
            root["licenses"], [{"expression": "LicenseRef-MinimalCode-1.0"}]
        )
        components = {item["name"]: item for item in bom["components"]}
        try:
            installed = metadata.version("httpx2")
        except metadata.PackageNotFoundError:
            installed = None
        if installed is not None:
            self.assertEqual(components["httpx2"]["version"], installed)
            self.assertTrue(components["httpx2"]["licenses"])
        refs = {item["ref"] for item in bom["dependencies"]}
        self.assertIn(root["bom-ref"], refs)


if __name__ == "__main__":
    unittest.main()
