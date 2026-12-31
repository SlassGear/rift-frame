"""What ships must carry its terms: the installer, the wheel and every offline bundle."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest import mock

from support import KIT, SmallComponents
from rift_frame import setup
from rift_frame.studio import install

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "desktop"))
import release  # noqa: E402
H3_NOTICE = ("MiniMax H3 is licensed under the MiniMax H3 Community License Agreement, "
             "Copyright © 2026 MiniMax. All Rights Reserved.")


def packaging():
    spec = importlib.util.spec_from_file_location("rift_frame_desktop_package", REPO / "desktop/package.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LicenseFilesTest(SmallComponents, unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.package = packaging()

    def assert_terms(self, out):
        self.assertEqual((out / "NOTICE").read_text(encoding="utf-8").strip(), H3_NOTICE)
        h3 = (out / "MiniMax-H3-LICENSE.txt").read_text(encoding="utf-8")
        self.assertIn("MiniMax H3 COMMUNITY LICENSE AGREEMENT", h3)
        self.assertIn("Exhibit A — Acceptable Use Policy", h3)
        for name in ("LICENSE", "THIRD_PARTY.md"):
            self.assertEqual((out / name).read_bytes(), (REPO / name).read_bytes())
        sums = dict(reversed(line.split("  ", 1)) for line in (out / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines())
        files = {path.relative_to(out).as_posix(): path for path in out.rglob("*") if path.is_file()}
        self.assertLessEqual({"LICENSE", "THIRD_PARTY.md", "NOTICE", "MiniMax-H3-LICENSE.txt"}, set(sums))
        for name, digest in sums.items():
            self.assertEqual(digest, hashlib.sha256(files[name].read_bytes()).hexdigest(), name)

    def test_the_offline_folder_of_a_release_carries_the_license_and_the_notice(self):
        self.small_components(self.root / "small")
        found = self.connect()
        self.serve(found.kit)
        # One weight of the folder before, linked; everything else comes from the network.
        self.weights(self.root / "before", "h3")
        out = self.root / "out"
        with mock.patch("builtins.print"):
            release.fill_bundle(out, "1.2.3", self.root / "before", ["h3", "runtime"], platform=install.platform_id())
        self.assertTrue((out / f"rift-frame-offline-1.2.3-{install.platform_id()}.json").is_file())
        self.assert_terms(out)

    def test_a_bundle_made_in_the_app_carries_them_too(self):
        folder = self.root / "bundle"
        folder.mkdir()
        (folder / "SHA256SUMS.txt").write_text("", encoding="utf-8")
        setup.write_notices(folder)
        self.assert_terms(folder)

    def test_the_installer_carries_the_terms_and_the_plugin_beside_the_source(self):
        with mock.patch.object(self.package, "python_tree"):
            self.package.make_desktop(SimpleNamespace(uv="uv", matting_tool=None, cadence_tool=None),
                                      self.root, self.root, None)
        self.assertTrue((self.root / "bin" / KIT.name).is_file())
        self.assertTrue((self.root / "licenses/kakunouko-THIRD_PARTY.txt").is_file())
        for name in ("LICENSE", "LICENSE-VI.md", "THIRD_PARTY.md"):
            self.assertEqual((self.root / "licenses" / name).read_bytes(), (REPO / name).read_bytes())
        self.assertTrue((self.root / "comfyui-rift-frame/LICENSE").read_text(encoding="utf-8").startswith("MIT License"))
        self.assertTrue((self.root / "comfyui-rift-frame/__init__.py").is_file())
        self.assertFalse((self.root / "source/rift_frame/comfyui-rift-frame").exists())

    def test_every_manifest_names_the_same_license(self):
        text = (REPO / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Functional Source License, Version 1.1, MIT Future License\n"))
        self.assertIn("Copyright 2026 winkidney / SlassGear (https://slassgear.com)", text)
        # GitHub and SPDX tools match the exact official text, so only the copyright line may be ours.
        self.assertIn("to deal in\nthe Software without restriction", text)
        self.assertIn('license = "FSL-1.1-MIT"', (REPO / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((REPO / "desktop/package.json").read_text(encoding="utf-8"))["license"], "FSL-1.1-MIT")

    def test_the_wheel_lists_files_only(self):
        # A pattern that also matches __pycache__ breaks the build in every checkout that has run the tests.
        (REPO / "comfyui-rift-frame/__pycache__").mkdir(exist_ok=True)
        listed = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]["data-files"]
        for pattern in (pattern for patterns in listed.values() for pattern in patterns):
            found = list(REPO.glob(pattern))
            self.assertTrue(found, pattern)
            self.assertTrue(all(path.is_file() for path in found), pattern)
        plugin = {path for pattern in listed["share/rift-frame/comfyui-rift-frame"] for path in REPO.glob(pattern)}
        self.assertEqual(plugin, {path for path in (REPO / "comfyui-rift-frame").iterdir() if path.is_file()})


if __name__ == "__main__":
    unittest.main()
