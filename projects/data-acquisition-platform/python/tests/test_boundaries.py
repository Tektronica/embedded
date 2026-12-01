"""Enforces package boundaries: shared imports none of the services, and services import only shared."""

import ast
import unittest
from pathlib import Path

PYTHON_ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("shared", "acquisition", "web", "notifications")
ALLOWED = {
    "shared": {"shared"},
    "acquisition": {"acquisition", "shared"},
    "web": {"web", "shared"},
    "notifications": {"notifications", "shared"},
}
HARDWARE_MODULES = {"board", "gpiozero", "w1thermsensor", "adafruit_dht"}


def imported_modules(package: str) -> set[str]:
    modules: set[str] = set()
    for path in (PYTHON_ROOT / package).rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module)
    return modules


def imported_modules_from_source(package: str) -> set[str]:
    modules: set[str] = set()
    for path in (PYTHON_ROOT / package / "src").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module)
    return modules


class PackageBoundaryTests(unittest.TestCase):
    def test_each_package_imports_only_itself_and_shared(self) -> None:
        for package in PACKAGES:
            used = {
                module.split(".")[1]
                for module in imported_modules(package)
                if module.startswith("data_acquisition.")
            }
            with self.subTest(package=package):
                self.assertLessEqual(used, ALLOWED[package])

    def test_hardware_libraries_stay_in_acquisition(self) -> None:
        for package in ("shared", "web", "notifications"):
            roots = {module.split(".")[0] for module in imported_modules(package)}
            with self.subTest(package=package):
                self.assertFalse(roots & HARDWARE_MODULES)
                self.assertFalse({root for root in roots if root.startswith("adafruit")})

    def test_flask_stays_in_web(self) -> None:
        for package in ("shared", "acquisition", "notifications"):
            roots = {module.split(".")[0] for module in imported_modules(package)}
            with self.subTest(package=package):
                self.assertNotIn("flask", roots)

    def test_only_acquisition_source_imports_the_database_writer(self) -> None:
        acquisition_imports = imported_modules_from_source("acquisition")
        self.assertIn("data_acquisition.shared.db.sqlite_writer", acquisition_imports)
        for package in ("web", "notifications"):
            imports = {
                module
                for module in imported_modules_from_source(package)
                if module == "data_acquisition.shared.db.sqlite_writer"
            }
            with self.subTest(package=package):
                self.assertFalse(imports)


if __name__ == "__main__":
    unittest.main()
