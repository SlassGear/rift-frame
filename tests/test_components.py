"""Weights and packs through kakunouko, and what versions before it left on the computer."""
import argparse
import contextlib
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from libkakunouko import Kit, KitError

import support
from rift_frame import core, setup
from rift_frame.studio import components, earlier, install, resources, tela, worker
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
        self.assertEqual(self.model_folders(found), [self.shared_models, weights])

    def test_a_folder_on_a_disk_that_is_away_is_not_made_on_another_disk(self):
        mount = self.root / "mounted"
        # Windows has no folder at all for a disk that is away.
        for away in ("missing",) if os.name == "nt" else ("missing", "empty mount point"):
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
        self.assertEqual(self.file(found, row)["path"], str(place))
        found.close()
        place.unlink()
        place.parent.rmdir()
        found = self.connect()
        self.assertEqual({file["status"] for file in components.Models(found).inspect()["files"]}, {"missing"})
        self.serve(found.kit)
        found.kit.install("h3")
        self.assertTrue(components.Models(found).inspect()["ready"])

    def test_the_program_folder_is_refused_for_what_must_stay(self):
        app, program = self.studio(), self.root / "program"
        source = program / "resources/studio/source"
        for folder in (source, source.parent / "skills", program / "mine"):
            folder.mkdir(parents=True)
        inside, here = str(program / "mine"), resources.Resources("desktop", source, source.parent / "skills", source.parent)
        with mock.patch.object(resources, "locate", return_value=here):
            for method, params in (
                    ("model.choose", {"component": setup.models()[0]["id"], "path": inside}), ("locations.set", {"kind": "models", "path": inside}),
                    ("locations.move", {"kind": "models", "path": inside}), ("bundle.create", {"folder": inside}),
                    ("bundle.import", {"path": inside, "reference": True})):
                with self.subTest(method), self.assertRaises(Notice) as caught:
                    app.kit_call(method, params)
                self.assertEqual(caught.exception.key, "error.programFolder")
            for method, params in (("project.new", {}), ("project.new", {"template": "basic"}),
                                   ("library.open", {"id": "case", "revision": 1, "mode": "template"})):
                with self.subTest(method, **params), self.assertRaises(Notice) as caught:
                    app.handle(method, {"path": inside, **params})
                self.assertEqual(caught.exception.key, "error.programFolder")
            self.assertEqual(list(Path(inside).iterdir()), [])
            (self.root / "program 2").mkdir()
            resources.refuse_program_folder(self.root / "program 2")
            for arguments in (["--json", "locations", "set", "--only", "models", inside], ["locations", "move", "models", inside],
                              ["use", setup.models()[0]["id"], inside + "/a"], ["adopt", "tela", inside], ["bundle", "import", "--reference", inside],
                              ["locations", "set", "models", inside, "--app", "rift-frame"], ["locations", "set", inside, "--app", "rift-frame", "models"],
                              ["bundle", "import", inside, "--reference", "--app", "rift-frame"], ["use", setup.models()[0]["id"], "--app", "rift-frame", inside + "/a"]):
                with self.subTest(arguments), mock.patch.object(system.subprocess, "call") as called, self.assertRaises(Notice) as caught:
                    system.kakunouko(argparse.Namespace(arguments=arguments))
                self.assertEqual(caught.exception.key, "error.programFolder")
                called.assert_not_called()
            outside = str(self.root / "program 2")
            with contextlib.chdir(inside), mock.patch.object(resources, "refuse_program_folder", side_effect=lambda folder: looked.append(folder)):
                for arguments, expected in ((["locations", "set", "models", outside, "--app", "rift-frame"], [outside]), (["locations", "set", "models", "new"], ["new"]),
                                            (["locations"], []), (["use", "x"], []), (["bundle", "import", inside], [])):
                    looked = []
                    with self.subTest(arguments), mock.patch.object(system.components, "Components", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                        system.kakunouko(argparse.Namespace(arguments=arguments))
                    self.assertEqual(looked, expected)
        app.handle("project.new", {"path": inside})
        with mock.patch.object(resources, "locate", return_value=here):
            app.handle("project.open", {"path": inside})  # One that is there already goes on working.

    def test_a_chosen_file_is_waited_for_only_while_its_disk_is_away(self):
        row = setup.models()[0]
        file = self.placed(self.root / "another disk", row, "weights.safetensors")
        app = self.studio()
        found = app.components
        self.serve(found.kit)
        found.kit.choose_model(row["id"], file)
        away = file.parent.rename(self.root / "away")
        self.assertEqual(self.file(found, row)["status"], "unreadable")
        with self.assertRaises(KitError) as caught:
            app.kit_call("install", {"feature": "h3"})
        self.assertEqual((caught.exception.key, self.asked), ("location.offline", []))
        away.rename(file.parent)
        file.unlink()
        self.assertEqual(self.file(found, row)["status"], "missing")
        app.kit_call("install", {"feature": "h3"})
        self.assertTrue(components.Models(found).inspect()["ready"])

    def test_the_app_starts_and_downloads_nothing_while_the_disk_of_the_models_is_away(self):
        disk = self.root / "disk"
        self.weights(disk / "models")
        found = self.connect()
        found.kit.set_location("models", disk / "models", keep=False)
        found.close()
        away = disk.rename(self.root / "away")
        app = self.studio()
        self.serve(app.components.kit)
        summary = app.models.inspect()
        self.assertEqual((summary["problem"], {file["status"] for file in summary["files"]}), (None, {"unreadable"}))
        self.assertEqual(app.model_issue(summary)["key"], "h3Setup.modelUnreadable")
        self.assertEqual(app.components.missing_bytes("h3"), 0)
        with self.assertRaises(KitError) as caught:
            app.kit_call("install", {"feature": "h3"})
        self.assertEqual(caught.exception.key, "location.offline")
        with self.assertRaises(Notice) as caught:
            setup.download_models(disk / "models")
        self.assertEqual(caught.exception.key, "location.offline")
        self.assertEqual((self.asked, disk.exists()), ([], False))
        away.rename(disk)
        self.assertTrue(app.models.inspect()["ready"])

    def test_an_old_folder_is_read_while_the_disk_of_the_first_one_is_away(self):
        disk, old = self.root / "disk", self.root / "previously chosen"
        found = self.connect(self.root / "another app")
        found.kit.set_location("models", disk / "models")
        found.close()
        disk.rename(self.root / "away")
        self.weights(old)
        self.chosen_before(old)
        found = self.connect()
        self.assertTrue(components.Models(found).inspect()["ready"])
        self.assertEqual(self.model_folders(found)[::len(self.model_folders(found)) - 1], [disk / "models", old])

    def test_weights_on_a_disk_that_cannot_hold_all_of_them_are_used_one_by_one(self):
        old = self.root / "previously chosen"
        self.weights(old)
        self.chosen_before(old)
        call = components.Connection.call

        def refused(kit, method, **options):
            if method == "locations.set":
                raise KitError("location.fileTooLarge")
            return call(kit, method, **options)

        with mock.patch.object(components.Connection, "call", refused):
            found = self.connect()
            self.assertTrue(components.Models(found).inspect()["ready"])
        self.assertNotIn(old, self.model_folders(found))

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

    def placed(self, folder, row, name=None):
        """The weights of one model as a file in `folder`."""
        path = Path(folder) / (name or Path(row["path"]).name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"weights of {row['id']}".encode())
        return path

    def file(self, found, row):
        return {file["id"]: file for file in components.Models(found).inspect()["files"]}[row["id"]]

    def another_tool_downloads(self):
        """Another tool in the middle of a download. The result ends it."""
        go_on, asked = threading.Event(), threading.Event()
        answer = support.Handler.do_GET

        def slow(handler):
            asked.set()
            go_on.wait(60)
            answer(handler)

        patched = mock.patch.object(support.Handler, "do_GET", slow)
        patched.start()
        self.addCleanup(patched.stop)
        other = self.connect(self.root / "another app")
        self.serve(other.kit)
        download = threading.Thread(target=lambda: other.kit.install("video-tools"))
        download.start()
        self.assertTrue(asked.wait(30))

        def end():
            go_on.set()
            download.join(30)

        self.addCleanup(end)
        return end

    def another_tool_moves(self):
        """Another tool that moves the models and waits for a third one to end, which the result does."""
        self.weights(self.shared_models)
        third, other = self.connect(self.root / "third app"), self.connect(self.root / "another app")
        waiting = threading.Event()
        third.kit.locations()

        def progress(step):
            if step["stage"] == "waiting":
                waiting.set()

        move = threading.Thread(target=lambda: other.kit.move_location("models", self.root / "moved", progress, own=True))
        move.start()
        self.assertTrue(waiting.wait(30))

        def end():
            third.close()
            move.join(30)
            other.close()

        self.addCleanup(end)
        return end

    def test_a_folder_is_taken_over_while_another_tool_downloads(self):
        old = self.root / "previously chosen"
        self.weights(old)
        self.chosen_before(old)
        end = self.another_tool_downloads()
        self.assertEqual(self.model_folders(self.connect())[0], old)
        end()

    def test_a_start_does_not_wait_until_another_tool_has_moved_its_files(self):
        old = self.root / "previously chosen"
        self.weights(old, "reference-motion")
        self.chosen_before(old)
        end = self.another_tool_moves()
        found = self.connect()
        with mock.patch.object(earlier, "WAIT", 0.5), mock.patch("sys.stderr"):
            before = time.monotonic()
            self.assertNotIn(old, self.model_folders(found))
            self.assertLess(time.monotonic() - before, 10)
        found.close()
        end()
        self.assertEqual(self.model_folders(self.connect()), [self.root / "moved", old])

    def test_closing_does_not_wait_for_a_start(self):
        old = self.root / "previously chosen"
        self.weights(old, "reference-motion")
        self.chosen_before(old)
        end = self.another_tool_moves()
        found = self.connect()
        with mock.patch.object(earlier, "WAIT", 60), mock.patch("sys.stderr"):
            start = threading.Thread(target=lambda: found.kit)
            start.start()
            while not found._opening.locked():
                time.sleep(0.01)
            time.sleep(1)
            close = threading.Thread(target=found.close)
            close.start()
            close.join(10)
            waiting = close.is_alive()
            close.join(30)
            start.join(30)
        end()
        self.assertFalse(waiting)

    def test_what_the_user_chose_later_is_not_forgotten_with_its_disk_away(self):
        row = setup.models()[0]
        for way in ("page", "another tool", "command"):
            with self.subTest(way):
                automatic = self.placed(self.shared_models / "custom" / row["sha256"], row)
                app = self.studio()
                found = app.components
                self.assertEqual(self.file(found, row)["path"], str(automatic))
                own = self.placed(self.root / f"disk {way}", row, "own.safetensors")
                if way == "page":
                    app.kit_call("model.choose", {"component": row["id"], "path": str(own)})
                elif way == "another tool":
                    other = self.connect(self.root / "another app")
                    other.kit.choose_model(row["id"], own)
                    other.close()
                    self.assertEqual(self.file(found, row)["path"], str(own))
                else:
                    with mock.patch.object(system.resources, "default_home", return_value=self.home):
                        system.kakunouko(argparse.Namespace(arguments=["--json", "use", row["id"], str(own)]))
                app.close()
                automatic.unlink()
                away = own.parent.rename(self.root / f"away {way}")
                found = self.connect()
                self.assertEqual(self.file(found, row)["status"], "unreadable")
                away.rename(own.parent)
                self.assertEqual(self.file(found, row)["path"], str(own))
                found.kit.choose_model(row["id"])
                found.close()
                (self.home / "chosen-models.json").unlink(missing_ok=True)

    def test_a_late_item_does_not_replace_what_the_user_chose_since(self):
        row = setup.models()[0]
        for state in ("ready", "offline"):
            with self.subTest(state):
                old = self.root / f"old disk {state}" / "old.safetensors"
                self.home.mkdir(exist_ok=True)
                core.write_json(self.home / "models.json", {"reference_files": {row["id"]: str(old)}})
                found = self.connect()
                self.assertEqual(self.file(found, row)["status"], "unreadable")
                own = self.placed(self.root / f"own disk {state}", row, "own.safetensors")
                found.kit.choose_model(row["id"], own)
                found.close()
                self.placed(old.parent, row, old.name)
                away = own.parent.rename(self.root / f"away {state}") if state == "offline" else None
                found = self.connect()
                self.assertEqual(self.file(found, row)["path"], None if away else str(own))
                if away:
                    away.rename(own.parent)
                    self.assertEqual(self.file(found, row)["path"], str(own))
                found.kit.choose_model(row["id"])
                found.close()
                self.assertEqual(self.file(self.connect(), row)["status"], "missing")  # The item is done.

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs a folder that this user cannot write to")
    def test_a_read_only_folder_does_not_replace_a_choice_whose_disk_is_away(self):
        row, weights = setup.models()[0], self.root / "read only"
        own = self.placed(self.root / "own disk", row, "own.safetensors")
        other = self.connect(self.root / "another app")
        other.kit.choose_model(row["id"], own)
        other.close()
        own.parent.rename(self.root / "away")
        self.weights(weights)
        self.chosen_before(weights)
        weights.chmod(0o555)
        self.addCleanup(weights.chmod, 0o755)
        found = self.connect()
        self.assertEqual(self.file(found, row)["path"], str(weights / row["path"]))  # Used until the disk is back.
        self.assertTrue(found.rows("h3")[row["id"]]["chosen"])
        self.assertTrue(components.Models(found).inspect()["ready"])

    def test_a_bundle_used_in_place_whose_disk_is_away_holds_up_only_its_own_models(self):
        disk = self.root / "disk"
        app = self.studio()
        kit = app.components.kit
        self.serve(kit)
        bundle = kit.create_bundle(disk / "bundle", ["h3"])
        kit.import_bundle(bundle, reference=True, model_folder=self.shared_models)
        for file in app.models.inspect()["files"]:
            self.assertTrue(Path(file["path"]).is_relative_to(disk), file["path"])
        away = disk.rename(self.root / "away")
        self.assertEqual({file["status"] for file in app.models.inspect()["files"]}, {"unreadable"})
        self.asked.clear()
        with self.assertRaises(KitError) as caught:
            app.kit_call("install", {"feature": "h3"})
        self.assertEqual((caught.exception.key, self.asked), ("location.offline", []))
        other = setup.models("reference-motion")
        self.assertGreater(app.components.missing_bytes("reference-motion"), 0)
        app.kit_call("install", {"feature": "reference-motion"})
        self.assertEqual(len(self.asked), len(other))
        for row in other:
            self.assertTrue((self.shared_models / row["path"]).is_file(), row["path"])
        self.assertFalse(disk.exists())
        away.rename(disk)
        self.assertTrue(app.models.inspect()["ready"])

    def test_a_file_behind_a_link_or_mount_point_whose_disk_is_away_is_waited_for(self):
        row = setup.models()[0]
        custom = self.shared_models / "custom"
        real = earlier.device
        for way in ("link", "mount point"):
            if way == "link" and os.name == "nt":
                continue
            with self.subTest(way):
                disk = self.root / f"disk {way}"
                place = disk if way == "link" else custom
                self.placed(place / row["sha256"], row)
                if way == "link":
                    custom.parent.mkdir(parents=True, exist_ok=True)
                    custom.symlink_to(disk, target_is_directory=True)
                (self.shared_models / "other.txt").write_text("the folder itself is there")
                other_disk = mock.patch.object(earlier, "device", side_effect=lambda path: (
                    -1 if Path(path).is_relative_to(custom) else real(path)))
                with other_disk:
                    found = self.connect()
                    self.assertEqual(self.file(found, row)["status"], "found")
                    found.close()
                    away = place.rename(self.root / f"away {way}")
                    if way == "mount point":
                        custom.mkdir()
                    app = self.studio()
                    self.serve(app.components.kit)
                    self.assertEqual(self.file(app.components, row)["status"], "unreadable")
                    with self.assertRaises(KitError) as caught:
                        app.kit_call("install", {"feature": "h3"})
                    self.assertEqual((caught.exception.key, self.asked), ("location.offline", []))
                    app.close()
                    # A record without the answer is not forgotten either.
                    memory = install.read_json(self.home / "chosen-models.json")
                    del memory["chosen"][row["id"]]["same_disk"]
                    core.write_json(self.home / "chosen-models.json", memory)
                    found = self.connect()
                    self.assertEqual(self.file(found, row)["status"], "unreadable")
                    if way == "mount point":
                        custom.rmdir()
                    away.rename(place)
                    self.assertEqual(self.file(found, row)["status"], "found")
                    found.kit.choose_model(row["id"])
                    found.close()
                custom.unlink() if way == "link" else None
                (self.home / "chosen-models.json").unlink()

    def test_a_mount_point_with_only_what_systems_leave_there_is_not_the_disk(self):
        folder = self.root / "mounted"
        for name in (".Trash-1000", "lost+found", "desktop.ini", "Thumbs.db", "System Volume Information", "$RECYCLE.BIN"):
            (folder / name).mkdir(parents=True)
        with mock.patch.object(earlier, "EMPTY_MAY_BE_AWAY", True):
            self.assertFalse(earlier.there(folder))
            (folder / "vae").mkdir()
            self.assertTrue(earlier.there(folder))

    def refused(self, app, key, feature="h3"):
        with self.assertRaises(KitError) as caught:
            app.kit_call("install", {"feature": feature})
        self.assertEqual((caught.exception.key, self.asked), (key, []))
        return caught.exception

    def test_an_earlier_model_folder_whose_disk_is_away_is_named_and_waited_for(self):
        old = self.root / "old disk/models"
        for way in ("missing", "empty mount point"):
            if way != "missing" and os.name == "nt":
                continue
            with self.subTest(way):
                old.mkdir(parents=True) if way != "missing" else None
                self.home.mkdir(exist_ok=True)
                self.chosen_before(old)
                app = self.studio()
                self.serve(app.components.kit)
                summary = app.models.inspect()
                self.assertEqual({file["status"] for file in summary["files"]}, {"unreadable"})
                self.assertEqual(app.model_issue(summary), {"key": "h3Setup.modelFolderAway", "values": {"folder": str(old)}})
                rows = app.kit_call("status", {"feature": "h3"})
                self.assertEqual({(row["state"], row["download_bytes"]) for row in rows}, {("offline", 0)})
                for method, params in (("repair", {"feature": "h3"}), ("bundle.create", {"folder": str(self.root / "b"), "features": []})):
                    with self.assertRaises(KitError) as caught:
                        app.kit_call(method, params)
                    self.assertEqual(caught.exception.key, "location.offline")
                self.refused(app, "location.offline")
                app.kit_call("install", {"feature": "video-tools"})  # Only its models wait.
                self.asked.clear()
                # The disk is connected while the app is open.
                self.weights(old)
                self.assertTrue(app.models.inspect()["ready"])
                app.kit_call("install", {"feature": "h3"})
                self.assertEqual((self.asked, self.model_folders(app.components)[0]), ([], old))
                app.close()
                old.rename(self.root / f"done {way}")
                (self.home / "brought-to-kakunouko.json").unlink()
                core.write_json(self.user / "slassgear/settings.json", {"schema_version": 1})

    def test_optional_models_in_an_earlier_folder_whose_disk_is_away_are_waited_for(self):
        old = self.root / "old disk/models"
        self.weights(self.shared_models)
        self.home.mkdir()
        self.chosen_before(old)
        app = self.studio()
        self.serve(app.components.kit)
        self.assertTrue(app.models.inspect()["ready"])
        for feature in setup.REFERENCE_GROUPS:
            with self.subTest(feature):
                group = app.models.groups()[feature]
                self.assertEqual({file["status"] for file in group["files"]}, {"unreadable"})
                self.assertEqual(group["waiting"], {"key": "location.offline", "folder": str(old)})
                rows = app.kit_call("status", {"feature": feature})
                self.assertEqual({(row["state"], row["download_bytes"]) for row in rows}, {("offline", 0)})
                self.refused(app, "location.offline", feature)
                for method, params in (("repair", {"feature": feature}),
                                       ("bundle.create", {"folder": str(self.root / "b"), "features": [feature]})):
                    with self.assertRaises(KitError) as caught:
                        app.kit_call(method, params)
                    self.assertEqual((caught.exception.key, self.asked), ("location.offline", []))
                with mock.patch.object(system.resources, "default_home", return_value=self.home), \
                        mock.patch.object(system.subprocess, "call") as program:
                    for arguments in (["install", feature], ["install", "--app", "rift-frame"], ["repair", feature]):
                        with self.assertRaises(Notice) as caught:
                            system.kakunouko(argparse.Namespace(arguments=arguments))
                        self.assertEqual(caught.exception.key, "location.offline")
                    program.assert_not_called()
        for feature in setup.REFERENCE_GROUPS:
            self.weights(old, feature)
        self.assertTrue(all(group["ready"] and not group["waiting"] for group in app.models.groups().values()))
        self.assertEqual(self.asked, [])

    def chosen_file_away(self):
        row = setup.models("reference-motion")[0]
        file = self.root / "old disk" / "own name.safetensors"
        self.home.mkdir(exist_ok=True)
        core.write_json(self.home / "models.json", {"reference_files": {row["id"]: str(file)}})
        app = self.studio()
        self.serve(app.components.kit)
        return row, file, app

    def optional(self, app, row):
        return next(each for each in app.kit_call("status", {"feature": "reference-motion"}) if each["id"] == row["id"])

    def test_a_file_chosen_in_an_earlier_version_whose_disk_is_away_is_waited_for(self):
        row, file, app = self.chosen_file_away()
        shown = self.optional(app, row)
        self.assertEqual((shown["state"], shown["download_bytes"], shown["path"], shown["chosen"]), ("offline", 0, str(file), True))
        others = [each for each in app.kit_call("status", {"feature": "reference-motion"}) if each["id"] != row["id"]]
        self.assertEqual({each["state"] for each in others}, {"missing"})  # Only that one model waits.
        self.assertEqual(self.refused(app, "location.offline", "reference-motion").values, {"folder": str(file)})
        app.kit_call("install", {"feature": "h3"})
        self.asked.clear()
        self.placed(file.parent, row, file.name)
        self.assertEqual(self.optional(app, row)["path"], str(file))
        app.kit_call("install", {"feature": "reference-motion"})
        self.assertEqual(len(self.asked), len(others))
        self.assertTrue(app.models.groups()["reference-motion"]["ready"])

    def test_a_chosen_file_is_waited_for_while_the_disk_of_a_model_folder_is_away_too(self):
        folder_disk, old = self.root / "disk A", self.root / "disk A/models"
        self.weights(old)
        self.home.mkdir()
        core.write_json(self.home / "models.json", {"root": str(old), "selected_root": str(old)})
        self.start()
        row = setup.models("reference-motion")[0]
        file = self.root / "disk B" / "own name.safetensors"
        self.chosen_before(old, reference_files={row["id"]: str(file)})
        self.start()
        away = folder_disk.rename(self.root / "away A")
        self.start()  # With both away kakunouko calls every model offline.
        away.rename(folder_disk)
        app = self.studio()
        self.serve(app.components.kit)
        self.assertEqual((self.optional(app, row)["state"], self.optional(app, row)["path"]), ("offline", str(file)))
        self.refused(app, "location.offline", "reference-motion")
        self.placed(file.parent, row, file.name)
        self.assertEqual(self.optional(app, row)["path"], str(file))

    def start(self):
        """One start of the app; kakunouko itself only starts on first use."""
        found = self.connect()
        found.kit.locations()
        found.close()

    def another_folder_away(self):
        """The model folder of another tool, on a disk that is away. The result connects it."""
        disk = self.root / "disk of another tool"
        other = self.connect(self.root / "another app")
        other.kit.set_location("models", disk / "models")
        other.close()
        away = disk.rename(self.root / "away")
        return lambda: away.rename(disk)

    def test_a_connected_file_is_taken_over_while_the_folder_of_another_tool_is_away(self):
        back = self.another_folder_away()
        row = setup.models("reference-motion")[0]
        file = self.placed(self.root / "disk B", row, "own name.safetensors")
        self.home.mkdir()
        core.write_json(self.home / "models.json", {"reference_files": {row["id"]: str(file)}})
        self.start()
        back()
        self.assertEqual(self.optional(self.studio(), row)["path"], str(file))

    def test_files_of_a_folder_are_taken_over_while_the_folder_of_another_tool_is_away(self):
        back = self.another_folder_away()
        old = self.root / "previously chosen"
        self.weights(old)
        self.chosen_before(old)
        call = components.Connection.call

        def refused(kit, method, **options):
            if method == "locations.set":
                raise KitError("location.fileTooLarge")
            return call(kit, method, **options)

        with mock.patch.object(components.Connection, "call", refused):
            self.start()
        back()
        files = components.Models(self.connect()).inspect()["files"]
        self.assertEqual({file["status"] for file in files}, {"found"})
        self.assertTrue(all(Path(file["path"]).is_relative_to(old) for file in files))

    def test_a_file_that_is_gone_for_good_can_be_forgotten_or_replaced(self):
        for way in ("forget", "replace", "command"):
            with self.subTest(way):
                row, file, app = self.chosen_file_away()
                self.assertEqual(self.optional(app, row)["state"], "offline")
                if way == "command":
                    with mock.patch.object(system.resources, "default_home", return_value=self.home):
                        system.kakunouko(argparse.Namespace(arguments=["--json", "use", row["id"]]))
                else:
                    own = self.placed(self.root / "own", row, "x.safetensors") if way == "replace" else ""
                    app.kit_call("model.choose", {"component": row["id"], "path": str(own)})
                wanted = "missing" if way != "replace" else "unverified"
                self.assertEqual(self.optional(app, row)["state"], wanted)  # The app that is open sees it, too.
                app.close()
                app = self.studio()
                self.assertEqual(self.optional(app, row)["state"], wanted)
                self.serve(app.components.kit)
                app.kit_call("install", {"feature": "reference-motion"})
                self.assertTrue(app.models.groups()["reference-motion"]["ready"])
                app.kit_call("model.choose", {"component": row["id"], "path": ""})
                app.close()
                (self.home / "brought-to-kakunouko.json").unlink()
                for path in self.shared_models.rglob("*.safetensors"):
                    path.unlink()

    def test_a_file_that_was_deleted_on_a_disk_that_is_there_is_downloaded(self):
        file = self.root / "old disk" / "another file"
        file.parent.mkdir()
        file.write_text("the disk is there")
        row, _, app = self.chosen_file_away()
        self.assertEqual(self.optional(app, row)["state"], "missing")
        app.kit_call("install", {"feature": "reference-motion"})
        self.assertTrue(app.models.groups()["reference-motion"]["ready"])

    def test_a_file_chosen_in_an_earlier_version_is_used_while_another_tool_moves(self):
        row, file, app = self.chosen_file_away()
        app.close()
        self.placed(file.parent, row, file.name)
        self.another_tool_moves()
        self.assertEqual(self.optional(self.studio(), row)["path"], str(file))

    def test_a_chosen_file_that_cannot_be_taken_over_yet_is_not_downloaded(self):
        row, file, app = self.chosen_file_away()
        self.placed(file.parent, row, file.name)
        call = components.Connection.call

        def busy(kit, method, **options):
            if method == "model.choose":
                raise KitError("store.busy")
            return call(kit, method, **options)

        with mock.patch.object(earlier, "PAUSE", 0), mock.patch("sys.stderr"):
            with mock.patch.object(components.Connection, "call", busy):
                self.refused(app, "store.busy", "reference-motion")
            self.assertEqual(self.optional(app, row)["path"], str(file))

    def test_an_earlier_model_folder_is_used_once_another_tool_has_moved_its_files(self):
        old = self.root / "previously chosen"
        self.weights(old)
        self.chosen_before(old)
        end = self.another_tool_moves()
        for weights in setup.models():
            (self.shared_models / weights["path"]).unlink()
        with mock.patch.object(earlier, "WAIT", 0.5), mock.patch.object(earlier, "PAUSE", 0), mock.patch("sys.stderr"):
            app = self.studio()
            self.serve(app.components.kit)
            self.assertEqual(app.model_issue(app.models.inspect())["key"], "h3Setup.modelFolderBusy")
            self.refused(app, "store.busy")
            end()
            self.assertTrue(app.models.inspect()["ready"])
        self.assertEqual(self.asked, [])

    def test_another_model_folder_ends_the_wait_for_the_earlier_one(self):
        old, new = self.root / "deleted", self.root / "new"
        self.home.mkdir()
        self.chosen_before(old)
        app = self.studio()
        self.serve(app.components.kit)
        self.refused(app, "location.offline")
        app.kit_call("locations.set", {"kind": "models", "path": str(new), "keep": True})
        summary = app.models.inspect()
        self.assertEqual((app.model_issue(summary)["key"], summary["waiting"]), ("h3Setup.modelsMissing", None))
        app.close()
        app = self.studio()
        self.serve(app.components.kit)
        self.assertEqual({file["status"] for file in app.models.inspect()["files"]}, {"missing"})
        app.kit_call("install", {"feature": "h3"})
        self.assertTrue(all(Path(file["path"]).is_relative_to(new) for file in app.models.inspect()["files"]))

    def test_commands_wait_for_an_earlier_model_folder_as_well(self):
        old, new = self.root / "deleted", self.root / "new"
        self.home.mkdir()
        self.chosen_before(old)
        found = self.connect()
        self.serve(found.kit)
        found.close()
        with mock.patch.object(system.resources, "default_home", return_value=self.home), mock.patch("sys.stderr"):
            with self.assertRaises(Notice) as caught:
                setup.download_models()
            self.assertEqual((caught.exception.key, caught.exception.values), ("location.offline", {"folder": str(old)}))
            for arguments in (["install"], ["--json", "install", "h3"], ["repair", "h3"]):
                with mock.patch.object(system.subprocess, "call") as program, self.assertRaises(Notice) as caught:
                    system.kakunouko(argparse.Namespace(arguments=arguments))
                self.assertEqual(caught.exception.key, "location.offline")
                program.assert_not_called()
            self.assertEqual(self.asked, [])
            paths = setup.download_models(new)
            self.assertTrue(all(Path(path).is_relative_to(new) for path in paths.values()))

    def test_the_folder_command_ends_the_wait_as_well(self):
        self.home.mkdir()
        self.chosen_before(self.root / "deleted")
        with mock.patch.object(system.resources, "default_home", return_value=self.home):
            system.kakunouko(argparse.Namespace(arguments=["--json", "locations", "set", "models", str(self.root / "new")]))
        self.assertIsNone(components.Models(self.connect()).inspect()["waiting"])

    def test_a_default_folder_that_nobody_chose_is_not_waited_for(self):
        self.home.mkdir()
        core.write_json(self.home / "models.json", {"root": str(self.shared_models), "reference_files": {}})
        summary = components.Models(self.connect()).inspect()
        self.assertEqual((summary["waiting"], {file["status"] for file in summary["files"]}), (None, {"missing"}))

    def test_an_old_folder_that_turns_up_late_is_read_while_the_disk_of_the_first_one_is_away(self):
        disk, old = self.root / "disk", self.root / "previously chosen"
        self.weights(disk / "models")
        self.home.mkdir()
        self.chosen_before(old)
        found = self.connect()
        found.kit.set_location("models", disk / "models")
        found.close()
        disk.rename(self.root / "away")
        self.weights(old)
        found = self.connect()
        self.assertTrue(components.Models(found).inspect()["ready"])
        self.assertEqual(self.model_folders(found)[0], disk / "models")

    def test_a_runtime_whose_disk_is_away_is_not_called_missing(self):
        disk = self.root / "disk"
        app = self.studio()
        self.serve(app.components.kit)
        self.assertFalse(app.pack.away())
        app.kit_call("locations.set", {"kind": "components", "path": str(disk / "packs"), "keep": True})
        app.kit_call("install", {"feature": "runtime"})
        disk.rename(self.root / "away")
        self.assertTrue(app.pack.away())
        with mock.patch.object(type(app.runtime.locations), "allows_local", False, create=True):
            self.assertEqual(app.runtime_issue(None), {"key": "h3Setup.runtimeAway"})

    def test_a_damaged_record_of_choices_hides_nothing(self):
        row = setup.models()[0]
        for damaged in ({"chosen": {row["id"]: "x"}, "refused": {row["id"]: "x"}}, {"chosen": {row["id"]: {"path": 1}}}, "x"):
            with self.subTest(damaged):
                core.write_json(self.home / "chosen-models.json", damaged)
                found = self.connect()
                self.assertEqual(self.file(found, row)["status"], "missing")
                found.close()

    def test_a_command_names_a_busy_store_once(self):
        with mock.patch.object(system.resources, "default_home", return_value=self.home), \
                mock.patch.object(components, "Connection", side_effect=KitError("store.busy")), \
                mock.patch.object(system.subprocess, "call") as program, self.assertRaises(Notice) as caught:
            system.kakunouko(argparse.Namespace(arguments=["status"]))
        self.assertEqual(caught.exception.key, "store.busy")
        program.assert_not_called()

    def test_an_old_folder_that_comes_back_late_is_left_when_nothing_is_missing(self):
        old = self.root / "old disk/models"
        self.home.mkdir()
        self.chosen_before(old)
        self.connect().kit.status("h3")
        for feature in ("h3", *setup.REFERENCE_GROUPS):
            self.weights(self.shared_models, feature)
        self.weights(old)
        found = self.connect()
        self.assertTrue(components.Models(found).inspect()["ready"])
        self.assertNotIn(old, self.model_folders(found))

    def test_a_file_that_the_user_stopped_using_is_not_found_again(self):
        row = setup.models()[0]
        place = self.placed(self.shared_models / "custom" / row["sha256"], row)
        for way in ("page", "command"):
            with self.subTest(way):
                app = self.studio()
                if way == "command":
                    app.kit_call("model.choose", {"component": row["id"], "path": str(place)})
                self.assertEqual(self.file(app.components, row)["path"], str(place))
                if way == "page":
                    app.kit_call("model.choose", {"component": row["id"], "path": ""})
                app.close()
                if way == "command":
                    with mock.patch.object(system.resources, "default_home", return_value=self.home):
                        system.kakunouko(argparse.Namespace(arguments=["use", row["id"]]))
                found = self.connect()
                self.assertEqual(self.file(found, row)["status"], "missing")
                found.close()

    def test_a_record_that_cannot_be_written_does_not_hide_the_models(self):
        row = setup.models()[0]
        self.placed(self.shared_models / "custom" / row["sha256"], row)
        app = self.studio()
        self.assertTrue(app.components.rows("h3")[row["id"]]["chosen"])
        own = self.placed(self.root / "own disk", row, "own.safetensors")
        with mock.patch.object(earlier.core, "write_json", side_effect=OSError("full")), mock.patch("sys.stderr"):
            app.kit_call("model.choose", {"component": row["id"], "path": str(own)})
            self.assertEqual(self.file(app.components, row)["path"], str(own))

    def test_something_the_user_asks_for_is_tried_at_once_after_a_failed_start(self):
        app = self.studio()
        app.components.close()
        app.components = components.Components(self.home)
        self.addCleanup(app.components.close)
        with mock.patch.object(components, "Connection", side_effect=KitError("store.busy")):
            self.assertEqual(components.Models(app.components).inspect()["problem"]["key"], "store.busy")
        self.assertEqual(components.Models(app.components).inspect()["problem"]["key"], "store.busy")
        self.assertTrue(app.kit_call("locations.get", {}))

    def test_only_a_reason_that_stops_the_download_too_ends_the_import_of_parts(self):
        self.earlier_parts()
        found = self.connect()
        pinned = found.pinned["comfy-runtime-cu130"]
        for key in ("internal", "bundle.damaged", "pack.incomplete"):
            with mock.patch.object(components.Connection, "import_bundle", side_effect=KitError(key)):
                earlier.import_parts(self.home, found.kit, pinned)
        for error in (KitError("disk.full"), KitError("location.notWritable"), InterruptedError("Stopped")):
            with mock.patch.object(components.Connection, "import_bundle", side_effect=error), self.assertRaises(type(error)):
                earlier.import_parts(self.home, found.kit, pinned)

    def test_the_download_command_names_the_reason(self):
        with mock.patch.dict("os.environ", RIFT_FRAME_KAKUNOUKO=str(self.root / "none")), self.assertRaises(Notice) as caught:
            setup.download_models()
        self.assertEqual(caught.exception.key, "kit.gone")

    def test_an_empty_folder_counts_where_a_disk_that_is_away_has_none(self):
        old = self.root / "previously chosen"
        old.mkdir()
        self.chosen_before(old)
        with mock.patch.object(earlier, "EMPTY_MAY_BE_AWAY", False):
            self.assertEqual(self.model_folders(self.connect())[0], old)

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


class LauncherTests(ComponentsCase):
    """The launcher of all SG tools reads the same list with a kakunouko of its own, also before the app was ever opened."""

    def launcher(self):
        kit = Kit(components.kit_program(), self.lock_file, "")
        self.addCleanup(kit.close)
        return kit

    def ready(self, found):
        engine = components.TelaPack(found)
        return (components.Models(found).inspect()["ready"], components.RuntimePack(found).ready(), engine.ready(),
                all(group["ready"] for group in components.Models(found).groups().values()))

    def test_every_feature_has_a_name_for_the_launcher(self):
        for row in setup.components()["features"]:
            self.assertEqual(set(row["title"]), {"zh-CN", "en"}, row["id"])

    def test_what_the_launcher_downloaded_is_ready_when_the_app_opens(self):
        launcher = self.launcher()
        self.serve(launcher)
        for feature in ("runtime", "h3", "tela", "reference-motion", "reference-video"):
            launcher.install(feature)
        self.assertFalse((self.user / "slassgear/apps/rift-frame.json").exists())
        asked = len(self.asked)
        found = self.connect()
        self.assertEqual(self.ready(found), (True,) * 4)
        for feature in found.features:
            if feature != "tela-rtx20":
                self.assertEqual(found.missing_bytes(feature), 0, feature)
                found.install(feature)
        self.assertEqual(len(self.asked), asked)

    def test_an_open_app_sees_what_the_launcher_downloads_and_the_other_way_round(self):
        found, launcher = self.connect(), self.launcher()
        self.serve(found.kit)
        self.assertEqual(self.ready(found), (False,) * 4)
        launcher.install("h3")
        self.assertTrue(components.Models(found).inspect()["ready"])
        found.install("runtime")
        self.assertEqual([row["state"] for row in launcher.status("runtime")], ["ready"])

    def test_the_weights_of_0141_are_used_after_the_launcher_downloaded_some(self):
        earlier = self.root / "chosen in 0.14.1"
        self.weights(earlier)
        core.write_json(self.home / "models.json", {"root": str(earlier), "selected_root": str(earlier)})
        launcher = self.launcher()
        self.serve(launcher)
        launcher.install("h3")
        self.weights(earlier, "reference-motion")
        asked = len(self.asked)
        found = self.connect()
        models = components.Models(found)
        self.assertTrue(models.inspect()["ready"] and models.groups()["reference-motion"]["ready"])
        found.install("reference-motion")
        self.assertEqual(len(self.asked), asked)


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
