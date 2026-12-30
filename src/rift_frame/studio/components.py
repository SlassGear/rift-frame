"""Model weights, the GPU runtime, tela and FFmpeg: kakunouko downloads them and keeps them for all SG tools.

data/components.json pins what this version needs, with the size and SHA-256 of every file.
"""
import os
from pathlib import Path
import shutil
import threading
import time

from libkakunouko import Kit, KitError

from .. import setup
from . import earlier, install
from .install import ffmpeg_tools, read_json

RUNTIME, H3, TELA, TELA_RTX20, VIDEO_TOOLS = "runtime", "h3", "tela", "tela-rtx20", "video-tools"
RUNTIME_PACK, TELA_PACK, TELA_LIBRARY, FFMPEG_PACK = "comfy-runtime-cu130", "tela", "tela-rtx20", "ffmpeg-lgpl"
# A file that was there before is used at once; kakunouko hashes it before it installs or repairs the feature.
USABLE = ("ready", "unverified")
LACKING = ("missing", "partial")
# Seconds before a start that failed is tried again. While another tool moves files each one waits for 5 s, and one
# look at the app's state asks many times.
PAUSE = 10


def kit_program():
    """The kakunouko program: in `bin` beside `source` of an installed app, in desktop/kit of a checkout."""
    root, name = Path(__file__).resolve().parents[3], "kakunouko.exe" if os.name == "nt" else "kakunouko"
    if (root / "bin" / name).is_file():
        return root / "bin" / name
    given = os.environ.get("RIFT_FRAME_KAKUNOUKO")
    if given:
        return Path(given)
    if (root / "desktop/kit" / name).is_file():
        return root / "desktop/kit" / name
    found = shutil.which("kakunouko")
    if found:
        return Path(found)
    raise KitError("kit.gone", "The kakunouko program is missing. In a checkout, run: python desktop/package.py kit. "
                   "With an installation from the wheel, put it on PATH")


def problem_of(error):
    """What the page for models and components needs to explain an error of kakunouko."""
    if isinstance(error, InterruptedError):
        return {"key": "cancelled"}
    if isinstance(error, KitError):
        return {"key": error.key, "detail": str(error), "values": error.values}
    return {"key": "app.failed", "detail": str(error)}


class Connection(Kit):
    ended = False

    def call(self, method, **options):
        try:
            return super().call(method, **options)
        except KitError as error:
            self.ended = self.ended or error.key == "kit.gone"
            raise


class Components:
    """The app's one connection to kakunouko, because moving a folder waits until nobody else uses it."""

    def __init__(self, home):
        self.home = Path(home)
        lock = setup.components()
        self.pinned = {row["id"]: row for row in lock["components"] if row["platform"] in ("any", install.platform_id())}
        self.features = {row["id"]: row["components"] for row in lock["features"]}
        self._kit, self._closed, self._opening = None, False, threading.Lock()
        self.failure, self.failed_at = None, 0
        self.memory, self.earlier = earlier.Memory(self.home), None

    @property
    def kit(self):
        """Started on first use, so that commands without models do without it."""
        with self._opening:
            if self._closed:
                raise KitError("kit.gone", "Rift Frame is closing")
            if self._kit and self._kit.ended:
                self._kit.close()  # It died; the next one takes over.
                self._kit = None
            if self._kit is None:
                failure = self.failure
                if failure and time.monotonic() - self.failed_at < PAUSE:
                    raise KitError(failure.key, str(failure), failure.values)
                try:
                    self._kit = self._start()
                    self.failure = None
                except KitError as error:
                    self.failure, self.failed_at = error, time.monotonic()
                    raise
            return self._kit

    def _start(self):
        program = kit_program()
        try:
            kit = Connection(program, setup.COMPONENTS, install.RELEASE.lstrip("v"), os.environ.get("RIFT_FRAME_APP", ""))
        except OSError as error:
            raise KitError("kit.gone", f"Could not start {program}: {error}") from error
        try:
            self.earlier = earlier.Earlier(self.home, kit, self.pinned, self.features, self.memory, lambda: self._closed)
            self.earlier.bring()
        except BaseException:
            kit.close()
            raise
        return kit

    def retry(self):
        """Try a start that failed again at once, because the user asks for something."""
        self.failure = None

    def choose_model(self, component, path="", cancelled=None):
        """What the user chose, or stopped using, is not decided for them again."""
        used = None if path else self.used_file(component)
        self.kit.call("model.choose", component=component, path=path, cancelled=cancelled)
        self.memory.user_chose(component, path, used)
        self.file_chosen(component)

    def used_file(self, component):
        rows = next((self.rows(feature) for feature, parts in self.features.items() if component in parts), {})
        return rows.get(component, {}).get("path")

    def waiting(self):
        """Why the model folder of an earlier version cannot be used yet, or None."""
        return self.earlier and self.earlier.waiting

    def reason(self, row):
        """Why a missing model may be somewhere that cannot be used yet, or None."""
        return self.earlier.reason(row["id"]) if row["kind"] == "model" and row["state"] in LACKING else None

    def file_chosen(self, component):
        if self.earlier:
            self.earlier.file_chosen(component)

    def look_again(self):
        """Try again to take over what an earlier version had."""
        self.retry()
        self.kit  # noqa: B018 - a new start tries it as well
        self.earlier.bring()

    def before_download(self, features=()):
        """Weights that the user already has are not downloaded again."""
        self.look_again()
        for feature in features or self.features:
            for row in self.kit.status(feature):
                problem = self.reason(row)
                if problem:
                    raise KitError(problem.key, str(problem), problem.values)

    def folder_chosen(self):
        if self.earlier:
            self.earlier.folder_chosen()

    def install(self, feature, progress=None, cancelled=None):
        self.before_download([feature])
        kit = self.kit
        if feature == RUNTIME and not self.folder(RUNTIME, RUNTIME_PACK):
            earlier.import_parts(self.home, kit, self.pinned[RUNTIME_PACK], progress, cancelled)
        kit.install(feature, progress, cancelled)

    def close(self):
        """Ends running downloads; they go on next time."""
        self._closed = True  # Before the lock: a start that waits for another tool holds it, and stops waiting.
        with self._opening:
            if self._kit:
                self._kit.close()
                self._kit = None

    def status(self, feature):
        """The state of every part of a feature. A missing model that an earlier version had, in its folder or as a chosen
        file, counts as being on a disk that is away."""
        kit = self.kit
        rows = kit.status(feature)
        if not any(self.reason(row) for row in rows):
            return rows
        self.earlier.look_again()
        return [self.shown(row) for row in kit.status(feature)]

    def shown(self, row):
        problem, file = self.reason(row), self.earlier.files.get(row["id"])
        if not problem or problem.key != "location.offline":
            return row
        # As for a file that kakunouko knows, the page offers to forget it.
        return dict(row, state="offline", download_bytes=0, **(dict(path=file.values["folder"], chosen=True) if file else {}))

    def rows(self, feature):
        rows = {row["id"]: row for row in self.status(feature)}
        self.memory.seen(rows)
        return rows

    def folder(self, feature, component):
        """Where a pack is, or None while it is not installed."""
        try:
            row = self.rows(feature)[component]
            return self.kit.path(component) if row["state"] in USABLE else None
        except KitError:
            return None

    def missing_bytes(self, feature):
        try:
            return sum(row["download_bytes"] for row in self.rows(feature).values())
        except KitError:
            return sum(file["size"] for ident in self.features[feature] for file in self.pinned[ident]["files"])


class Models:
    """The weights as the app sees them. A file with the right size counts; kakunouko hashes it when it installs."""

    STATUS = {"ready": "found", "unverified": "found", "offline": "unreadable"}

    def __init__(self, components):
        self.components = components

    def files(self, feature):
        """The weights of one feature; when kakunouko does not answer all are missing and the problem says why."""
        try:
            rows, problem = self.components.rows(feature), None
        except KitError as error:
            rows, problem = {}, problem_of(error)
        files = []
        for ident in self.components.features[feature]:
            pinned, row = self.components.pinned[ident], rows.get(ident, {})
            files.append(dict(id=ident, path=row.get("path"), status=self.STATUS.get(row.get("state"), "missing"),
                              size=pinned["files"][0]["size"], subdir=pinned["path"].partition("/")[0]))
        return files, problem

    def inspect(self):
        files, problem = self.files(H3)
        return dict(files=files, problem=problem, **self.summary(files))

    def summary(self, files):
        ready, waiting = all(row["status"] == "found" for row in files), self.components.waiting()
        return dict(ready=ready, waiting=dict(key=waiting.key, folder=waiting.values["folder"]) if waiting and not ready else None)

    def groups(self):
        """Optional weights for reference motion and reference video."""
        result = {}
        for group in setup.REFERENCE_GROUPS:
            files, _ = self.files(group)
            result[group] = dict(files=files, **self.summary(files))
        return result

    @staticmethod
    def reference(row):
        # File metadata only distinguishes cache entries and runtime model sets.
        return dict(path=row["path"], identity=install.fingerprint(Path(row["path"])))

    def optional_paths(self):
        """Found optional weights, keyed like paths(); missing ones simply stay unavailable."""
        return {row["id"]: dict(self.reference(row), subdir=row["subdir"]) for group in self.groups().values()
                for row in group["files"] if row["status"] == "found"}

    def paths(self):
        summary = self.inspect()
        if not summary["ready"]:
            raise install.Notice("error.modelsRequired", "Download the four model weights or choose their folder in Settings")
        return {row["id"]: self.reference(row) for row in summary["files"]}


class RuntimePack:
    """Python, PyTorch and ComfyUI. The folder is shared with other SG tools, so nothing here writes to it."""

    def __init__(self, components):
        self.components, self.home = components, components.home

    @property
    def root(self):
        return self.components.folder(RUNTIME, RUNTIME_PACK)

    def ready(self):
        return self.root is not None

    def away(self):
        """Whether it is installed on a disk that is not connected."""
        try:
            return self.components.rows(RUNTIME)[RUNTIME_PACK]["state"] == "offline"
        except KitError:
            return False


class TelaPack:
    """The pinned tela release and the FFmpeg tools it runs.

    tela reads the first, last and pose pictures by running ffprobe and ffmpeg found on PATH, and its releases ship
    neither; the pinned LGPL FFmpeg is therefore put first on the tela worker's PATH. RIFT_FRAME_TELA_ENGINE may point
    at an unpacked release for development; it is used as is, with FFmpeg from PATH unless the pinned tools are there.

    Official releases have no code for RTX 20-series cards. For those our build of the same source
    (.github/workflows/tela-rtx20.yml) is a pack of its own: its library is loaded instead of the official one, with
    everything else from the official folder, which stays as released.
    """

    def __init__(self, components):
        self.components, self.home = components, components.home
        self.version = components.pinned[TELA_PACK]["version"]
        self.gpu_lock, self.gpu_found = threading.Lock(), None
        override = os.environ.get("RIFT_FRAME_TELA_ENGINE")
        self.override = Path(override).expanduser().resolve() if override else None

    def gpu(self):
        """The GPU tela would use, or None. Asked once, in a child process: a broken driver must not take Studio down.

        RIFT_FRAME_TELA_GPU="7.5 NVIDIA GeForce RTX 2060" stands in for the driver's answer in tests.
        """
        with self.gpu_lock:
            if self.gpu_found is None:
                self.gpu_found = (install.find_gpu(),)
            return self.gpu_found[0]

    def build(self):
        from . import tela
        return "official" if self.override else tela.gpu_build(self.gpu())

    @property
    def beta(self):
        return self.build() == "rtx20"

    @property
    def feature(self):
        """What to install for tela on this GPU."""
        return TELA_RTX20 if self.beta else TELA

    def issue(self):
        """Why tela cannot run on this computer's GPU, or None."""
        return None if self.build() else {"key": "engine.telaGpu", "values": {"gpu": self.gpu()["name"]}}

    def merged(self):
        """The folder in which versions before kakunouko put our library into the official package, or None."""
        root = self.home / "engines/tela-v0.5.26-rtx20"
        pinned = self.components.pinned
        try:
            info = read_json(root / "installed.json")
        except (OSError, ValueError):
            return None
        wanted = [pinned[ident]["files"][0]["sha256"] for ident in (TELA_PACK, TELA_LIBRARY)]
        return root if [info.get("sha256"), info.get("library_sha256")] == wanted else None

    def engine(self):
        """The official folder and the library to load instead of the one in it, or None; both None when not installed."""
        from . import tela
        if self.override:
            return (self.override if tela.find_library(self.override) else None), None
        root = self.components.folder(self.feature, TELA_PACK)
        if not self.beta:
            return root, None
        library = self.components.folder(TELA_RTX20, TELA_LIBRARY)
        if root and library:
            return root, tela.library_path(library)
        return self.merged(), None

    def location(self):
        return self.engine()[0]

    def tools_dir(self):
        """The folder with the pinned ffmpeg and ffprobe, or None when they are not installed."""
        root = self.components.folder(VIDEO_TOOLS, FFMPEG_PACK)
        return root and root / "bin"

    def tools_ready(self):
        if self.tools_dir():
            return True
        return bool(self.override and all(shutil.which(Path(name).stem) for name in ffmpeg_tools()))

    def ready(self):
        return not self.issue() and self.location() is not None and self.tools_ready()

    def status(self):
        root, issue, tools = self.location(), self.issue(), self.tools_ready()
        gpu = None if self.override else self.gpu()
        return dict(ready=bool(root and tools and not issue), gpu=gpu and gpu["name"], beta=self.beta, issue=issue,
                    engine_ready=root is not None, tools_ready=tools, version=self.version, feature=self.feature,
                    size=self.components.missing_bytes(VIDEO_TOOLS if root else self.feature), path=root and str(root),
                    development=bool(self.override), earlier=root is not None and root == self.merged())

    def tools_size(self):
        return self.components.pinned[FFMPEG_PACK]["files"][0]["size"]
