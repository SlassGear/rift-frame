"""Weights and packs through kakunouko, and what versions before it left on the computer."""
import argparse
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from libkakunouko import KitError

import support
from rift_frame import core, setup
from rift_frame.studio import components, install, tela, worker
from rift_frame.studio.cli import system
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


    def test_the_program_that_ended_is_started_again(self):
        found = self.connect()
        self.serve(found.kit)
        found.kit._process.kill()
        found.kit._process.wait()
        with self.assertRaises(KitError):
            found.kit.status("h3")
        self.assertFalse(components.Models(found).inspect()["problem"])

    def test_a_start_that_failed_is_not_tried_again_at_once(self):
        # Another tool that moves files makes every start wait for seconds, and one state asks many times.
        with mock.patch.object(components, "Connection", side_effect=KitError("store.busy")) as start:
            found = self.connect()
            for _ in range(5):
                self.assertEqual(components.Models(found).inspect()["problem"]["key"], "store.busy")
            self.assertEqual(start.call_count, 1)
        found.failed_at -= components.PAUSE
        self.assertFalse(components.Models(found).inspect()["problem"])

    def test_an_installed_app_uses_its_own_program(self):
        name = "kakunouko.exe" if os.name == "nt" else "kakunouko"
        (self.root / "studio/bin").mkdir(parents=True)
        (self.root / "studio/bin" / name).touch()
        with mock.patch.object(components, "__file__", str(self.root / "studio/source/rift_frame/studio/components.py")):
            self.assertEqual(components.kit_program(), self.root / "studio/bin" / name)


class EarlierVersionTests(ComponentsCase):
    def chosen_before(self, folder, **more):
        core.write_json(self.home / "models.json", {"root": str(folder), "selected_root": str(folder), **more})

    def model_folders(self, found):
        return [Path(row["path"]) for row in found.kit.locations()["models"]]

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs a folder that this user cannot write to")
    def test_weights_in_a_read_only_folder_are_used_and_block_nothing(self):
        weights = self.root / "read only"
        self.weights(weights)
        self.chosen_before(weights)
        weights.chmod(0o555)
        self.addCleanup(weights.chmod, 0o755)
        runtime = self.earlier_pack(f"runtimes/h3-runtime-v0.14.1-{install.platform_id()}-cu130", "comfy-runtime-cu130", "manifest_sha256")
        found = self.connect()
        summary = components.Models(found).inspect()
        self.assertEqual((summary["ready"], summary["problem"]), (True, None))
        self.assertEqual({Path(row["path"]).parents[1] for row in summary["files"]}, {weights})
        self.assertEqual(components.RuntimePack(found).root, runtime)
        self.assertEqual(self.model_folders(found), [self.shared_models])

    def test_a_folder_on_a_disk_that_is_away_is_not_made_on_another_disk(self):
        mount = self.root / "mounted"
        for away in ("missing", "empty mount point"):
            with self.subTest(away):
                folder = mount / "models" if away == "missing" else mount
                mount.mkdir(exist_ok=True)
                self.chosen_before(folder)
                found = self.connect()
                self.assertFalse(components.Models(found).inspect()["ready"])
                self.assertEqual(list(mount.iterdir()), [])
                found.close()
                self.weights(folder)
                found = self.connect()
                self.assertTrue(components.Models(found).inspect()["ready"])
                self.assertEqual(self.model_folders(found)[0], folder)
                found.close()
                folder.rename(self.root / f"done {away.partition(' ')[0]}")
                (self.home / "brought-to-kakunouko.json").unlink()
                core.write_json(self.user / "slassgear/settings.json", {"schema_version": 1})

    def test_one_item_that_cannot_be_taken_over_does_not_block_the_others(self):
        broken = {
            "a damaged list": lambda: (self.home / "models.json").write_text("{", encoding="utf-8"),
            "a list of another shape": lambda: core.write_json(self.home / "models.json", ["x"]),
            "an address no longer allowed": lambda: core.write_json(
                self.home / "download-sources.json", {"schema_version": 1, "models": "http://mirror.test", "runtime": None}),
        }
        folder = self.earlier_pack("engines/tela-v0.5.26", "tela")
        for name, damage in broken.items():
            with self.subTest(name), mock.patch("sys.stderr"):
                damage()
                found = self.connect()
                self.assertIsNone(components.Models(found).inspect()["problem"])
                self.assertEqual(components.TelaPack(found).engine()[0], folder)
                found.close()
        # The kit itself refuses one item.
        (self.home / "brought-to-kakunouko.json").unlink()
        with mock.patch.object(components.Connection, "adopt", side_effect=KitError("store.busy")), mock.patch("sys.stderr"):
            self.assertIsNone(components.Models(self.connect()).inspect()["problem"])

    def test_the_folder_chosen_in_another_tool_stays_the_first(self):
        other, old = self.root / "chosen elsewhere", self.root / "previously chosen"
        found = self.connect(self.root / "another app")
        found.kit.set_location("models", other)
        found.close()
        self.weights(old)
        self.chosen_before(old)
        found = self.connect()
        self.assertTrue(components.Models(found).inspect()["ready"])
        self.assertEqual(self.model_folders(found), [other, old])

    def test_the_default_folder_in_use_stays_the_first_and_an_unused_one_does_not(self):
        old = self.root / "previously chosen"
        self.weights(old)
        self.chosen_before(old)
        self.assertEqual(self.model_folders(self.connect())[0], old)
        (self.home / "brought-to-kakunouko.json").unlink()
        core.write_json(self.user / "slassgear/settings.json", {"schema_version": 1})
        found = self.connect(self.root / "another app")
        found.kit.set_location("models", self.shared_models)
        found.close()
        self.assertEqual(self.model_folders(self.connect()), [self.shared_models, old])

    def test_a_file_that_was_found_and_is_gone_is_looked_for_again(self):
        row = setup.models()[0]
        place = self.shared_models / "custom" / row["sha256"] / Path(row["path"]).name
        place.parent.mkdir(parents=True)
        place.write_bytes(f"weights of {row['id']}".encode())
        found = self.connect()
        files = {file["id"]: file for file in components.Models(found).inspect()["files"]}
        self.assertEqual((files[row["id"]]["path"], files[row["id"]]["chosen"]), (str(place), True))
        found.close()
        place.unlink()
        place.parent.rmdir()
        found = self.connect()
        self.assertEqual({file["status"] for file in components.Models(found).inspect()["files"]}, {"missing"})
        self.serve(found.kit)
        found.kit.install("h3")
        self.assertTrue(components.Models(found).inspect()["ready"])

    def test_a_chosen_file_that_is_gone_can_be_forgotten(self):
        row = setup.models()[0]
        file = self.root / "another disk" / "weights.safetensors"
        file.parent.mkdir()
        file.write_bytes(f"weights of {row['id']}".encode())
        found = self.connect()
        found.kit.choose_model(row["id"], file)
        file.unlink()
        shown = {entry["id"]: entry for entry in components.Models(found).inspect()["files"]}
        self.assertEqual((shown[row["id"]]["status"], shown[row["id"]]["chosen"]), ("unreadable", True))
        self.assertFalse(any(entry["chosen"] for ident, entry in shown.items() if ident != row["id"]))
        found.kit.choose_model(row["id"])
        shown = {entry["id"]: entry for entry in components.Models(found).inspect()["files"]}
        self.assertEqual((shown[row["id"]]["status"], shown[row["id"]]["chosen"]), ("missing", False))

    def earlier_parts(self):
        folder = self.home / f"downloads/h3-runtime-v0.14.1-{install.platform_id()}-cu130"
        folder.mkdir(parents=True)
        for file in self.row("comfy-runtime-cu130")["files"]:
            (folder / file["name"]).write_bytes(self.served[file["name"]])
        return folder

    def studio(self):
        app = worker.Studio(self.home, online_library=False)
        self.addCleanup(app.close)
        return app

    def test_parts_that_0141_had_downloaded_are_not_downloaded_again(self):
        folder, app = self.earlier_parts(), self.studio()
        self.serve(app.components.kit)
        app.kit_call("install", {"feature": "runtime"})
        self.assertEqual((app.pack.ready(), self.asked), (True, []))
        self.assertTrue(any(folder.iterdir()))

    def test_a_damaged_part_of_0141_is_downloaded(self):
        folder, app = self.earlier_parts(), self.studio()
        part = sorted(folder.iterdir())[0]
        part.write_bytes(b"x" * part.stat().st_size)
        self.serve(app.components.kit)
        app.kit_call("install", {"feature": "runtime"})
        self.assertTrue(app.pack.ready())
        self.assertIn(part.name, self.asked)

    def test_commands_without_a_worker_take_the_earlier_files_over_first(self):
        old = self.root / "previously chosen"
        self.weights(old)
        self.chosen_before(old)
        with mock.patch.object(system.resources, "default_home", return_value=self.home):
            with mock.patch.object(system.subprocess, "call", return_value=0) as program:
                system.kakunouko(argparse.Namespace(arguments=["status"]))
                self.assertEqual(program.call_args.args[0][-1], "status")
            self.assertEqual(self.model_folders(self.connect())[0], old)
            (self.home / "brought-to-kakunouko.json").unlink()
            core.write_json(self.user / "slassgear/settings.json", {"schema_version": 1})
            with mock.patch("sys.stderr"):
                paths = setup.download_models()
        self.assertTrue(all(Path(path).is_relative_to(old) for path in paths.values()))

    def test_a_bundle_is_made_with_its_licenses_or_not_at_all(self):
        with mock.patch.object(system.subprocess, "call") as program, self.assertRaises(Notice) as caught:
            system.kakunouko(argparse.Namespace(arguments=["--json", "bundle", "create", "x"]))
        self.assertIn("setup bundle", str(caught.exception))
        program.assert_not_called()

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
