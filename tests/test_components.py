"""Weights and packs through kakunouko, and what versions before it left on the computer."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import support
from rift_frame import core, setup
from rift_frame.studio import components, install, tela
from rift_frame.studio.messages import Notice


class ComponentsCase(support.SmallComponents, unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="Rift Frame 模型 ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.small_components(self.root)
        self.home = self.root / "app"

    def earlier_pack(self, name, ident, field="sha256", value=None):
        """A folder as the installer of an earlier version left it."""
        folder = self.home / name
        for place, data in self.pack_contents()[ident].items():
            (folder / place).parent.mkdir(parents=True, exist_ok=True)
            (folder / place).write_bytes(data)
        value = value or self.row(ident)["adopt"][0]["value"]
        core.write_json(folder / "installed.json", {field: value})
        return folder


class DownloadTests(ComponentsCase):
    def test_everything_missing_is_downloaded_once_and_then_used(self):
        found = self.connect()
        models, pack = components.Models(found), components.RuntimePack(found)
        self.serve(found.kit)
        self.assertFalse(models.inspect()["ready"] or pack.ready())
        with self.assertRaises(Notice) as caught:
            models.paths()
        self.assertEqual(caught.exception.key, "error.modelsRequired")
        for feature in ("h3", "runtime"):
            found.kit.install(feature)
        self.assertEqual({row["path"] for row in models.paths().values()},
                         {str(self.shared_models / row["path"]) for row in setup.models()})
        self.assertTrue(install.interpreter(pack.root).is_file())
        self.assertEqual(found.missing_bytes("h3"), 0)
        asked = len(self.asked)
        found.kit.install("h3")
        self.assertEqual(len(self.asked), asked)

    def test_the_download_command_returns_every_place(self):
        found = self.connect()
        self.serve(found.kit)
        with mock.patch("sys.stderr"):
            paths = setup.download_models(self.root / "elsewhere")
        self.assertEqual({key: Path(path).read_bytes() for key, path in paths.items()},
                         {row["id"]: f"weights of {row['id']}".encode() for row in setup.models()})
        self.assertTrue(all(Path(path).is_relative_to(self.root / "elsewhere") for path in paths.values()))

    def test_a_missing_program_is_a_reason_and_not_a_crash(self):
        with mock.patch.dict("os.environ", RIFT_FRAME_KAKUNOUKO=str(self.root / "none")):
            found = self.connect()
            summary = components.Models(found).inspect()
            self.assertEqual((summary["ready"], summary["problem"]["key"]), (False, "kit.gone"))
            self.assertFalse(components.RuntimePack(found).ready())
            self.assertFalse(components.TelaPack(found).status()["ready"])


class EarlierVersionTests(ComponentsCase):
    def test_runtime_engines_and_weights_of_0141_are_used_where_they_are(self):
        folders = [self.earlier_pack(f"runtimes/h3-runtime-v0.14.1-{install.platform_id()}-cu130", "comfy-runtime-cu130",
                                     "manifest_sha256"),
                   self.earlier_pack("engines/tela-v0.5.26", "tela"),
                   self.earlier_pack("engines/ffmpeg-n8.1.4-18-g22b33bc196", "ffmpeg-lgpl")]
        weights = self.root / "previously chosen"
        self.weights(weights)
        core.write_json(self.home / "models.json", {"root": str(weights), "selected_root": str(weights)})
        found = self.connect()
        models, pack, engine = components.Models(found), components.RuntimePack(found), components.TelaPack(found)
        self.assertEqual(pack.root, folders[0])
        self.assertEqual((engine.engine(), engine.tools_dir()), ((folders[1], None), folders[2] / "bin"))
        self.assertTrue(engine.ready())
        self.assertTrue(models.inspect()["ready"])
        self.assertEqual(sum(found.missing_bytes(name) for name in ("runtime", "tela", "h3")), 0)

        # Each is taken over once: what the user changes afterwards stays.
        found.kit.set_location("models", self.root / "new place", keep=False)
        found.close()
        again = self.connect()
        self.assertFalse(components.Models(again).inspect()["ready"])
        self.assertTrue(all(folder.is_dir() for folder in folders))

    def test_a_folder_of_another_version_is_left_alone(self):
        self.earlier_pack(f"runtimes/h3-runtime-v0.14.1-{install.platform_id()}-cu130", "comfy-runtime-cu130",
                          "manifest_sha256", "0" * 64)
        self.assertIsNone(components.RuntimePack(self.connect()).root)

    def test_a_model_folder_on_a_disk_that_is_away_is_asked_for_again(self):
        self.home.mkdir()
        (self.root / "file").touch()
        core.write_json(self.home / "models.json", {"root": str(self.root / "file/models")})
        found = self.connect()
        self.assertFalse(components.Models(found).inspect()["ready"])
        found.close()
        (self.root / "file").unlink()
        self.weights(self.root / "file/models")
        self.assertTrue(components.Models(self.connect()).inspect()["ready"])

    def test_chosen_files_and_mirrors_are_kept(self):
        row = next(iter(setup.models("reference-motion")))
        file = self.root / "somewhere else.safetensors"
        file.write_bytes(f"weights of {row['id']}".encode())
        core.write_json(self.home / "models.json", {"reference_files": {row["id"]: str(file)}})
        core.write_json(self.home / "download-sources.json",
                        {"schema_version": 1, "models": "https://models.test", "runtime": "https://packs.test/x/"})
        found = self.connect()
        self.assertEqual(components.Models(found).optional_paths()[row["id"]]["path"], str(file))
        mirrors = found.kit.mirrors()
        self.assertEqual([mirrors[kind].rstrip("/") for kind in ("models", "packs")], ["https://models.test", "https://packs.test/x"])

    def test_the_old_modelscope_preset_is_not_an_address_the_user_insists_on(self):
        core.write_json(self.home / "download-sources.json", {"models": "https://modelscope.cn/models", "runtime": None})
        self.assertFalse(any(self.connect().kit.mirrors().values()))

    def test_weights_another_tool_keeps_under_its_own_name_are_found(self):
        row = setup.models()[0]
        place = self.shared_models / "custom" / row["sha256"] / Path(row["path"]).name
        place.parent.mkdir(parents=True)
        place.write_bytes(f"weights of {row['id']}".encode())
        files = {file["id"]: file for file in components.Models(self.connect()).inspect()["files"]}
        self.assertEqual((files[row["id"]]["status"], files[row["id"]]["path"]), ("found", str(place)))


class Rtx20Tests(ComponentsCase):
    CARD = {"RIFT_FRAME_TELA_GPU": "7.5 NVIDIA GeForce RTX 2060"}

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict("os.environ", self.CARD))

    def test_our_library_is_loaded_from_its_own_folder_beside_the_untouched_release(self):
        found = self.connect()
        engine = components.TelaPack(found)
        self.serve(found.kit)
        status = engine.status()
        self.assertEqual((status["feature"], status["beta"], status["ready"]), ("tela-rtx20", True, False))
        found.kit.install(engine.feature)
        root, library = engine.engine()
        self.assertTrue(engine.ready())
        self.assertEqual(library.read_bytes(), b"library for RTX 20")
        self.assertEqual(tela.library_path(root).read_bytes(), b"official library")
        self.assertFalse(library.is_relative_to(root))
        with mock.patch.dict("os.environ", RIFT_FRAME_TELA_GPU="8.9 NVIDIA GeForce RTX 4070"):
            self.assertEqual(components.TelaPack(found).engine(), (root, None))

    def test_the_merged_folder_of_an_earlier_version_still_runs(self):
        folder = self.earlier_pack("engines/tela-v0.5.26-rtx20", "tela")
        record = dict(sha256=self.row("tela")["files"][0]["sha256"], library_sha256=self.row("tela-rtx20")["files"][0]["sha256"])
        core.write_json(folder / "installed.json", record)
        engine = components.TelaPack(self.connect())
        self.assertEqual(engine.engine(), (folder, None))
        self.assertEqual(engine.status()["size"], self.row("ffmpeg-lgpl")["files"][0]["size"])
        core.write_json(folder / "installed.json", dict(record, library_sha256="0" * 64))
        self.assertEqual(engine.engine(), (None, None))

    def test_a_card_without_any_build_is_named(self):
        with mock.patch.dict("os.environ", RIFT_FRAME_TELA_GPU="7.5 NVIDIA GeForce GTX 1660"):
            engine = components.TelaPack(self.connect())
            self.assertFalse(engine.ready())
            self.assertEqual(engine.status()["issue"], {"key": "engine.telaGpu", "values": {"gpu": "NVIDIA GeForce GTX 1660"}})


if __name__ == "__main__":
    unittest.main()
