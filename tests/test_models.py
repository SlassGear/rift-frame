import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import support  # noqa: F401
from rift_frame import cli, setup


class SharedModelsTests(unittest.TestCase):
    def test_model_commands_default_to_shared_home(self):
        self.assertEqual(cli.parser().parse_args(["prepare-runtime", "--runtime", ".runtime"]).models_dir, Path.home() / "Models/shared")
        # Without a folder kakunouko's own is used, which the user may have changed.
        self.assertIsNone(cli.parser().parse_args(["download-models"]).models_dir)


class PreparedRuntimeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.runtime = Path(directory.name)
        self.record = {"schema_version": 1, "python": "/runtime/venv/bin/python", "sources": {}, "models": {}}
        (self.runtime / "runtime.json").write_text(json.dumps(self.record))
        self.earlier = self.runtime / "data/custom_nodes/H3CharacterStudio"
        self.earlier.mkdir(parents=True)
        (self.earlier / "__init__.py").write_text("earlier release")

    def prepare(self, returncode=0, **options):
        with patch.object(setup, "verify_models") as verify, \
                patch.object(setup.subprocess, "run", return_value=SimpleNamespace(returncode=returncode)) as run:
            try:
                return setup.prepare(self.runtime, options.pop("models_root", setup.model_root()), **options)
            finally:
                verify.assert_not_called()
                self.runs = [call.args[0] for call in run.call_args_list]

    def test_preparing_an_existing_runtime_again_writes_the_current_node_folder(self):
        result = self.prepare()
        self.assertEqual(self.runs, [["/runtime/venv/bin/python", "-I", "-c", "import rift_frame"]])
        self.assertEqual(json.loads((self.runtime / "runtime.json").read_text()), self.record)
        self.assertEqual(result, dict(self.record, updated=["data/custom_nodes/RiftFrame"]))
        nodes = self.runtime / "data/custom_nodes/RiftFrame"
        self.assertTrue((nodes / "LICENSE").read_text(encoding="utf-8").startswith("MIT License"))
        self.assertEqual((nodes / "motion.py").read_bytes(), (setup.plugin_source() / "motion.py").read_bytes())
        self.assertEqual((self.earlier / "__init__.py").read_text(), "earlier release")
        with patch.object(setup.subprocess, "call", return_value=0) as call:
            setup.launch(self.runtime)
        command = call.call_args.args[0]
        self.assertEqual(command[command.index("--whitelist-custom-nodes") + 1], "RiftFrame")

    def test_a_runtime_without_the_new_wheel_is_refused_before_anything_is_written(self):
        with self.assertRaisesRegex(ValueError, "cannot import rift_frame.*pip install --no-deps dist/rift_frame"):
            self.prepare(returncode=1)
        self.assertFalse((self.runtime / "data/custom_nodes/RiftFrame").exists())

    def test_options_that_would_be_ignored_are_refused(self):
        for options, flag in ((dict(models_root=self.runtime / "elsewhere"), "--models-dir"),
                              (dict(install_gpu=True), "--install-gpu"), (dict(wheelhouse="/wheels"), "--wheelhouse")):
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, f"already prepared and {flag} would be ignored"):
                self.prepare(**options)
            self.assertEqual(self.runs, [])
        self.assertFalse((self.runtime / "data/custom_nodes/RiftFrame").exists())

if __name__ == "__main__":
    unittest.main()
