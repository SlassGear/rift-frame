from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

import support
from rift_frame import core
from rift_frame.studio import components, h3_api, install, project, runtime, worker
from rift_frame.studio.messages import Notice
from rift_frame.studio.runtime_location import Layout


REPO = Path(__file__).resolve().parents[1]


class H3StartupTest(support.SmallComponents, unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.small_components(self.root, h3={"h3-model": "weights/h3.bin"})
        self.model_root = self.shared_models
        self.patch(core, "digest", side_effect=AssertionError("found weights must not be hashed here"))
        self.ensure = self.patch(runtime.Runtime, "ensure", return_value={})
        self.patch(runtime.Runtime, "running", return_value=True)
        self.checkout = self.root / "checkout"
        self.profile = self.root / "profile"

    def patch(self, target, name, **kwargs):
        patcher = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def write_weights(self, root, data=None):
        self.weights(root, data=data)

    def offline_bundle(self):
        """As version 0.14.1 made them: the weights below models, beside a list."""
        folder = self.root / "offline"
        self.write_weights(folder / "models")
        path = folder / "rift-frame-offline-v0.14.1-linux-x64.json"
        core.write_json(path, {"schema": "rift-frame-offline-bundle", "schema_version": 1, "models": []})
        return path

    def choose_models(self, studio, folder):
        studio.kit_call("locations.set", {"kind": "models", "path": str(folder), "keep": False})

    def write_runtime(self, folder):
        layout = Layout.packed(folder)
        for marker in (layout.python, layout.comfy / "main.py", layout.birefnet / "birefnet/models/birefnet.py"):
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        return layout

    def launch(self, *, development=True, runtime_available=True, dev_runtime=None):
        if development and runtime_available:
            self.write_runtime(self.checkout / ".runtime")
        studio = worker.Studio(self.profile, prepare_h3=True,
                               checkout=self.checkout if development else None, dev_runtime=dev_runtime)
        self.addCleanup(studio.close)
        return studio

    def wait_for_phase(self, studio, phase):
        deadline = time.monotonic() + 5
        readiness = None
        while time.monotonic() < deadline:
            state = studio.current()
            readiness = state["h3"]
            if readiness["phase"] == phase:
                return state
            time.sleep(.02)
        self.fail(f"Expected {phase}, last readiness was {readiness}")

    def wait_for_job(self, store, job, state):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if store.job(job)["state"] == state:
                return
            time.sleep(.02)
        self.fail(f"Expected job {state}, last state was {store.job(job)['state']}")

    def test_existing_weights_of_the_right_size_start_h3_without_hashing_them(self):
        self.write_weights(self.model_root, b"another content")
        first = self.launch()
        state = self.wait_for_phase(first, "ready")
        self.assertTrue(state["models"]["ready"])
        self.assertEqual(state["pack"]["source"], "automatic")
        self.ensure.assert_called_once()
        first.close()

        second = self.launch()
        self.assertTrue(self.wait_for_phase(second, "ready")["models"]["ready"])
        self.assertEqual(self.ensure.call_count, 2)

    def test_startup_reports_existing_weights_even_without_a_runtime(self):
        self.write_weights(self.model_root)
        studio = self.launch(development=False)
        state = self.wait_for_phase(studio, "blocked")
        self.assertEqual(state["h3"]["issue"]["key"], "h3Setup.runtimeMissing")
        self.assertEqual(state["models"]["files"][0]["status"], "found")
        self.assertTrue(state["models"]["ready"])
        self.ensure.assert_not_called()

    def test_bundle_can_be_reviewed_but_not_referenced_while_starting(self):
        self.write_weights(self.model_root)
        path = self.offline_bundle()
        release = threading.Event()
        self.ensure.side_effect = lambda **_: release.wait(5)
        studio = self.launch()
        try:
            state = self.wait_for_phase(studio, "starting")
            self.assertTrue(studio.kit_call("bundle.inspect", {"path": str(path)})["ready"])
            self.assertFalse(state["models"]["selectable"])
            with self.assertRaises(Notice) as caught:
                studio.kit_call("bundle.import", {"path": str(path), "reference": True})
            self.assertEqual(caught.exception.key, "h3Setup.configurationBusy")
        finally:
            release.set()
        self.assertTrue(self.wait_for_phase(studio, "ready")["models"]["selectable"])

    def test_broken_optional_workshop_does_not_prevent_h3_using_the_imported_weights(self):
        path = self.offline_bundle()
        addon = path.parent / "matting"
        addon.mkdir()
        (addon / "studio-manifest.json").write_text("[]", encoding="utf-8")
        studio = self.launch()
        self.wait_for_phase(studio, "blocked")
        result = studio.kit_call("bundle.import", {"path": str(path), "reference": True})
        self.assertEqual(result["warning"]["key"], "matting.badManifest")
        state = self.wait_for_phase(studio, "ready")
        self.assertEqual(Path(state["models"]["files"][0]["path"]), path.parent / "models/weights/h3.bin")
        self.assertIsNone(state["matting"]["version"])
        self.ensure.assert_called_once()

    def test_nothing_runs_while_kakunouko_replaces_files(self):
        self.write_weights(self.model_root)
        studio = self.launch()
        self.wait_for_phase(studio, "ready")
        close = self.patch(runtime.Runtime, "close", return_value=True)
        seen = {}

        def call(method, **_):
            seen.update(method=method, h3=studio.current()["h3"], ready=studio.h3_running(), accepts=studio.queue_running())
            with self.assertRaises(Notice):
                studio.kit_call("clean", {"paths": []})
            return {}

        real = studio.components.kit
        fake = mock.Mock(wraps=real, ended=False)
        fake.call.side_effect = lambda method, **given: call(method) if method == "locations.move" else real.call(method, **given)
        with mock.patch.object(studio.components, "_kit", fake):
            studio.kit_call("locations.move", {"kind": "models", "path": str(self.root / "new"), "own": True})
        self.assertEqual((seen["method"], seen["ready"], seen["accepts"]), ("locations.move", False, False))
        self.assertEqual(seen["h3"], {"phase": "blocked", "issue": {"key": "h3Setup.changing"}})
        close.assert_called_once()
        self.wait_for_phase(studio, "ready")

    def test_known_missing_weights_are_reported_without_hashing(self):
        self.write_weights(self.model_root)
        self.lock["components"].append({**self.row("h3-model"), "id": "missing-model", "path": "weights/missing.bin"})
        next(row for row in self.lock["features"] if row["id"] == "h3")["components"].append("missing-model")
        self.write_lock()
        studio = self.launch()
        self.assertEqual(self.wait_for_phase(studio, "blocked")["h3"]["issue"],
                         {"key": "h3Setup.modelsMissing", "values": {"count": 1}})
        self.ensure.assert_not_called()

    def test_selecting_existing_models_rechecks_and_starts_h3(self):
        studio = self.launch()
        status = self.wait_for_phase(studio, "blocked")["h3"]
        self.assertEqual(status["issue"]["key"], "h3Setup.modelsMissing")
        self.ensure.assert_not_called()

        selected = self.root / "previously downloaded"
        self.write_weights(selected)
        self.choose_models(studio, selected)
        self.assertEqual(self.wait_for_phase(studio, "ready")["models"]["files"][0]["path"], str(selected / "weights/h3.bin"))
        self.ensure.assert_called_once()

    def test_selecting_existing_models_lists_them_without_a_runtime(self):
        studio = self.launch(development=False)
        self.assertFalse(self.wait_for_phase(studio, "blocked")["models"]["ready"])
        selected = self.root / "previously downloaded"
        self.write_weights(selected)
        self.choose_models(studio, selected)

        state = self.wait_for_phase(studio, "blocked")
        self.assertTrue(state["models"]["ready"])
        self.assertEqual(state["models"]["files"][0]["path"], str(selected / "weights/h3.bin"))
        self.assertEqual(state["h3"]["issue"]["key"], "h3Setup.runtimeMissing")
        self.ensure.assert_not_called()

    def test_missing_weights_and_missing_runtime_have_separate_reasons(self):
        studio = self.launch(development=False)
        state = self.wait_for_phase(studio, "blocked")
        self.assertEqual(state["models"]["issue"]["key"], "h3Setup.modelsMissing")
        self.assertEqual(state["h3"]["issue"]["key"], "h3Setup.runtimeMissing")
        self.ensure.assert_not_called()

    def test_runtime_installation_starts_h3_using_existing_weights(self):
        self.write_weights(self.model_root)
        studio = self.launch(development=False)
        self.assertTrue(self.wait_for_phase(studio, "blocked")["models"]["ready"])
        self.serve(studio.components.kit)
        steps = []
        studio.kit_call("install", {"feature": "runtime"}, steps.append)
        state = self.wait_for_phase(studio, "ready")
        self.assertTrue(state["pack"]["ready"] and steps)
        self.ensure.assert_called_once()

    def test_discovery_reads_prepared_runtime_json_without_resolving_venv_python(self):
        self.write_weights(self.model_root)
        folder = self.checkout / ".runtime"
        layout = self.write_runtime(folder / "payload")
        python = folder / "venv" / ("Scripts/python.exe" if __import__("os").name == "nt" else "bin/python")
        python.parent.mkdir(parents=True)
        try:
            python.symlink_to(layout.python)
        except OSError as error:
            self.skipTest(f"File symlinks unavailable: {error}")
        core.write_json(folder / "runtime.json", dict(python=str(python.relative_to(folder)),
            sources=dict(comfyui=str(layout.comfy.relative_to(folder)), birefnet=str(layout.birefnet.relative_to(folder)))))
        studio = self.launch(runtime_available=False)
        self.assertEqual(self.wait_for_phase(studio, "ready")["pack"]["source"], "automatic")
        # Discovery canonicalizes the folder (Windows temp may be an 8.3 short name) but keeps the venv symlink.
        self.assertEqual(studio.runtime.layout().python, folder.resolve() / python.relative_to(folder))
        self.assertNotEqual(python, python.resolve())

    def test_manual_runtime_is_persisted_and_invalid_choice_does_not_replace_it(self):
        self.write_weights(self.model_root)
        manual = self.root / "existing CUDA runtime"
        configured = self.write_runtime(manual)
        studio = self.launch(runtime_available=False)
        self.assertEqual(self.wait_for_phase(studio, "blocked")["h3"]["issue"]["key"], "h3Setup.devRuntime")
        studio.dispatch("runtime.select", {"path": str(manual)})
        state = self.wait_for_phase(studio, "ready")
        self.assertEqual(state["pack"]["source"], "manual")
        self.assertEqual(state["pack"]["path"], str(manual))
        self.assertEqual(studio.runtime.layout(), configured)
        with self.assertRaises(install.Notice) as failure:
            studio.dispatch("runtime.select", {"path": str(self.root / "not a runtime")})
        self.assertEqual(failure.exception.key, "h3Setup.invalidRuntime")
        self.assertEqual(studio.runtime.layout(), configured)
        studio.close()

        override = self.root / "launch config.json"
        core.write_json(override, self.write_runtime(self.root / "overridden").record())
        reopened = self.launch(dev_runtime=override)
        self.assertEqual(self.wait_for_phase(reopened, "ready")["pack"]["path"], str(manual))
        reopened.dispatch("runtime.auto", {})
        self.assertEqual(self.wait_for_phase(reopened, "ready")["pack"]["source"], "override")
        self.assertEqual(reopened.runtime.locations.locate().path, override)

    def test_stale_manual_runtime_can_be_reset_to_discovery(self):
        self.write_weights(self.model_root)
        missing = self.root / "removed runtime"
        core.write_json(self.profile / "local-runtime.json", {"path": str(missing)})
        studio = self.launch()
        state = self.wait_for_phase(studio, "blocked")
        self.assertEqual(state["pack"]["path"], str(missing))
        self.assertEqual(state["h3"]["issue"]["key"], "h3Setup.invalidRuntime")
        self.ensure.assert_not_called()
        studio.dispatch("runtime.auto", {})
        self.assertEqual(self.wait_for_phase(studio, "ready")["pack"]["source"], "automatic")
        self.ensure.assert_called_once()

    def test_packaged_studio_does_not_adopt_manual_or_development_runtime(self):
        self.write_weights(self.model_root)
        local = self.root / "ignored local runtime"
        self.write_runtime(local)
        core.write_json(self.profile / "local-runtime.json", {"path": str(local)})
        studio = self.launch(development=False, dev_runtime=local)
        self.assertEqual(self.wait_for_phase(studio, "blocked")["h3"]["issue"]["key"], "h3Setup.runtimeMissing")
        with self.assertRaises(install.Notice):
            studio.dispatch("runtime.select", {"path": str(local)})
        self.ensure.assert_not_called()

    def test_start_failure_can_retry_with_existing_models(self):
        self.write_weights(self.model_root)
        self.ensure.side_effect = [ValueError("fixture driver error"), {}]
        studio = self.launch()
        status = self.wait_for_phase(studio, "failed")["h3"]
        self.assertEqual(status["issue"], {"key": "h3Setup.startFailed", "detail": "fixture driver error"})

        studio.dispatch("h3.check", {})
        self.wait_for_phase(studio, "ready")
        self.assertEqual(self.ensure.call_count, 2)

    def launch_api(self, *, key="test-key", **options):
        self.patch(h3_api, "tools", return_value=["ffprobe", "ffmpeg"])
        install.EngineChoice(self.profile).set(engine="api", api_provider="minimax")
        if key:
            h3_api.ApiKeys(self.profile).set("minimax", key)
        studio = self.launch(**options)
        folder = self.root / "project"
        folder.mkdir()
        return studio, studio.open(folder, create=True).get("id")

    def open_native(self, studio, id):
        deadline = time.monotonic() + 5
        while True:
            try:
                return studio.dispatch("native.open", {"project": id})
            except ValueError as error:
                # The check that just finished, or the idle queue, may hold the GPU lock for a moment.
                if "current Studio GPU task" not in str(error) or time.monotonic() > deadline:
                    raise
                time.sleep(.01)

    def test_hosted_h3_can_be_ready_while_comfyui_lacks_the_runtime(self):
        self.write_weights(self.model_root)
        studio, id = self.launch_api(development=False)
        state = self.wait_for_phase(studio, "ready")
        with self.assertRaises(Notice) as caught:
            studio.dispatch("native.open", {"project": id})
        self.assertEqual(caught.exception.key, "h3Setup.runtimeMissing")
        self.assertEqual(state["native_issue"], {"key": "h3Setup.runtimeMissing"})
        self.ensure.assert_not_called()

    def test_hosted_h3_can_be_ready_while_comfyui_lacks_the_weights(self):
        studio, id = self.launch_api()
        state = self.wait_for_phase(studio, "ready")
        with self.assertRaises(Notice) as caught:
            studio.dispatch("native.open", {"project": id})
        self.assertEqual((caught.exception.key, caught.exception.values), ("h3Setup.modelsMissing", {"count": 1}))
        self.assertEqual(state["native_issue"], {"key": "h3Setup.modelsMissing", "values": {"count": 1}})
        self.ensure.assert_not_called()

    def test_the_missing_runtime_is_named_before_a_missing_api_key(self):
        studio, _ = self.launch_api(key=None, development=False)
        state = self.wait_for_phase(studio, "blocked")
        self.assertEqual(state["h3"]["issue"]["key"], "h3Setup.apiKeyMissing")
        self.assertEqual(state["native_issue"], {"key": "h3Setup.runtimeMissing"})

    def test_comfyui_opens_with_every_engine_when_its_files_are_present(self):
        self.write_weights(self.model_root)
        self.patch(components.TelaPack, "ready", return_value=True)
        self.patch(worker.Studio, "probe_tela")
        self.patch(runtime.Runtime, "close", return_value=True)
        self.patch(runtime.Runtime, "native", return_value="http://127.0.0.1:1")
        studio, id = self.launch_api()
        for engine in install.ENGINES:
            with self.subTest(engine=engine):
                self.wait_for_phase(studio, "ready")
                studio.engine.set(engine=engine)
                studio.request_h3_preparation()
                self.assertIsNone(self.wait_for_phase(studio, "ready")["native_issue"])
                self.assertEqual(self.open_native(studio, id), "http://127.0.0.1:1")

    def test_a_check_requested_while_comfyui_opens_does_not_close_it(self):
        self.write_weights(self.model_root)
        close = self.patch(runtime.Runtime, "close", return_value=True)
        self.patch(runtime.Runtime, "native_active", side_effect=lambda: opened.is_set())
        opened = threading.Event()
        studio, id = self.launch_api()
        self.wait_for_phase(studio, "ready")
        close.reset_mock()

        def native(*_, **__):
            studio.dispatch("h3.check", {})
            time.sleep(.1)  # long enough for the check to run now if it did not wait for the GPU lock
            opened.set()
            return "http://127.0.0.1:1"

        self.patch(runtime.Runtime, "native", side_effect=native)
        self.open_native(studio, id)
        self.wait_for_phase(studio, "ready")
        close.assert_not_called()

    def test_close_cancels_automatic_runtime_start(self):
        self.write_weights(self.model_root)
        starting = threading.Event()

        def ensure(*, cancelled):
            starting.set()
            while not cancelled():
                time.sleep(.01)
            raise InterruptedError("startup cancelled")

        self.ensure.side_effect = ensure
        studio = self.launch()
        self.assertTrue(starting.wait(5))
        self.assertEqual(studio.current()["h3"]["phase"], "starting")
        self.assertEqual(studio.prepare_exit(), {"busy": False})
        studio.close()
        self.assertFalse(studio.h3_preparer.is_alive())
        self.ensure.assert_called_once()

    def test_waiting_gpu_jobs_stay_queued_while_recovery_and_rgba_continue(self):
        folder = self.root / "project"
        folder.mkdir()
        store = project.Project(folder, create=True)
        try:
            unsubmitted, submitted, toonout, rgba = store.enqueue([
                ("h3", {"label": "unsubmitted"}, None),
                ("h3", {"label": "submitted"}, None),
                ("pixels", {"label": "ToonOut", "source": {"mode": "toonout"}}, None),
                ("pixels", {"label": "RGBA", "source": {"mode": "rgba"}}, None),
            ])
            store.update(unsubmitted, "running")
            store.update(submitted, "running")
            core.write_json(store.owned("runs", submitted) / "job.json", {"submission_attempts": 1})
        finally:
            store.close()
        core.write_json(self.root / "profile" / "recent.json", [str(folder)])
        self.patch(worker.Studio, "execute", return_value={})
        studio = self.launch()
        opened = studio.active
        self.wait_for_phase(studio, "blocked")
        self.wait_for_job(opened, submitted, "done")
        self.wait_for_job(opened, rgba, "done")
        self.assertEqual(opened.job(unsubmitted)["state"], "reconcile")
        self.assertEqual(opened.job(toonout)["state"], "queued")

        self.write_weights(self.model_root)
        studio.dispatch("h3.check", {})
        self.wait_for_phase(studio, "ready")
        self.wait_for_job(opened, unsubmitted, "done")
        self.wait_for_job(opened, toonout, "done")

        (self.model_root / "weights/h3.bin").unlink()
        self.wait_for_phase(studio, "blocked")
        waiting = studio.start_job(opened, "h3", {"label": "wait for existing weights"})
        offline = studio.start_job(opened, "pixels", {"label": "RGBA", "source": {"mode": "rgba"}})
        self.wait_for_job(opened, offline, "done")
        self.assertEqual(opened.job(waiting)["state"], "queued")

    def test_owned_runtime_not_yet_listening_does_not_count_as_busy(self):
        home = self.root / "startup-profile"
        found = self.connect(home)
        service = runtime.Runtime(home, self.root, components.Models(found), components.RuntimePack(found))
        instance = "a" * 32
        service.instance = service.starting_instance = instance
        service.process = mock.Mock()
        with mock.patch.object(service, "state", return_value=dict(instance=instance, key="fixture",
                               base=str(home / "comfy" / instance), url="http://127.0.0.1:14081")), \
                mock.patch.object(runtime.generation, "request") as request:
            self.assertFalse(service.exit_admission(True))
            request.assert_not_called()

    def test_temporary_weight_read_failure_leaves_scheduler_alive(self):
        self.write_weights(self.model_root)
        studio = self.launch()
        self.wait_for_phase(studio, "ready")
        folder = self.root / "project"
        folder.mkdir()
        opened = studio.open(folder, create=True)
        inspect = studio.models.inspect
        transient = True

        def inspect_after_error():
            nonlocal transient
            if transient:
                transient = False
                raise FileNotFoundError("model file moved during inspection")
            return inspect()

        with mock.patch.object(studio.models, "inspect", side_effect=inspect_after_error), \
                mock.patch.object(studio, "execute", return_value={}):
            job = studio.start_job(opened, "h3", {"label": "wait for model inspection"})
            self.wait_for_job(opened, job, "done")
        self.assertFalse(transient)
        self.assertTrue(studio.scheduler.is_alive())

    def test_a_replaced_weight_has_another_identity(self):
        self.write_weights(self.model_root)
        models = components.Models(self.connect(self.profile))
        before = models.paths()["h3-model"]
        self.assertEqual(before["path"], str(self.model_root / "weights/h3.bin"))
        self.write_weights(self.model_root, b"different bytes")
        self.assertNotEqual(before["identity"], models.paths()["h3-model"]["identity"])

    def test_runtime_and_model_folder_cannot_change_during_a_task(self):
        self.write_weights(self.model_root)
        studio = self.launch()
        self.wait_for_phase(studio, "ready")
        folder = self.root / "project"
        folder.mkdir()
        opened = studio.open(folder, create=True)
        replacement = self.root / "replacement"
        replacement.mkdir()
        started, finish = threading.Event(), threading.Event()

        def execute(_project, _task):
            started.set()
            finish.wait(5)
            return {}

        with mock.patch.object(studio, "execute", side_effect=execute):
            job = studio.start_job(opened, "h3", {"label": "using the old model folder"})
            try:
                self.assertTrue(started.wait(5))
                self.assertFalse(studio.current()["models"]["selectable"])
                with self.assertRaisesRegex(ValueError, "current task"):
                    self.choose_models(studio, replacement)
                with self.assertRaisesRegex(ValueError, "current task"):
                    studio.dispatch("runtime.select", {"path": str(self.checkout / ".runtime")})
                self.assertFalse(studio.runtime.locations.preference.exists())
                self.assertEqual(Path(studio.models.inspect()["files"][0]["path"]), self.model_root / "weights/h3.bin")
            finally:
                finish.set()
            self.wait_for_job(opened, job, "done")
