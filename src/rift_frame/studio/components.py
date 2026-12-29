"""Model weights, the GPU runtime, tela and FFmpeg: kakunouko downloads them and keeps them for all SG tools.

data/components.json pins what this version needs, with the size and SHA-256 of every file.
"""
import os
from pathlib import Path
import shutil
import threading

from libkakunouko import Kit, KitError

from .. import core, setup
from . import install
from .install import ffmpeg_tools, read_json

RUNTIME, H3, TELA, TELA_RTX20, VIDEO_TOOLS = "runtime", "h3", "tela", "tela-rtx20", "video-tools"
RUNTIME_PACK, TELA_PACK, TELA_LIBRARY, FFMPEG_PACK = "comfy-runtime-cu130", "tela", "tela-rtx20", "ffmpeg-lgpl"
# A file that was there before is used at once; kakunouko hashes it before it installs or repairs the feature.
USABLE = ("ready", "unverified")


def kit_program():
    """The kakunouko program: in `bin` beside `source` of an installed app, in desktop/kit of a checkout."""
    given = os.environ.get("RIFT_FRAME_KAKUNOUKO")
    if given:
        return Path(given)
    root, name = Path(__file__).resolve().parents[3], "kakunouko.exe" if os.name == "nt" else "kakunouko"
    for path in (root / "bin" / name, root / "desktop/kit" / name):
        if path.is_file():
            return path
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


class Components:
    """The app's one connection to kakunouko, because moving a folder waits until nobody else uses it."""

    def __init__(self, home):
        self.home = Path(home)
        self.brought_path = self.home / "brought-to-kakunouko.json"
        lock = setup.components()
        self.pinned = {row["id"]: row for row in lock["components"] if row["platform"] in ("any", install.platform_id())}
        self.features = {row["id"]: row["components"] for row in lock["features"]}
        self._kit, self._closed, self._opening = None, False, threading.Lock()

    @property
    def kit(self):
        """Started on first use, so that commands without models do without it."""
        with self._opening:
            if self._closed:
                raise KitError("kit.gone", "Rift Frame is closing")
            if self._kit is None:
                program = kit_program()
                try:
                    kit = Kit(program, setup.COMPONENTS, install.RELEASE.lstrip("v"), os.environ.get("RIFT_FRAME_APP", ""))
                except OSError as error:
                    raise KitError("kit.gone", f"Could not start {program}: {error}") from error
                try:
                    self._bring(kit)
                    self._find_other_places(kit)
                except BaseException:
                    kit.close()
                    raise
                self._kit = kit
            return self._kit

    def close(self):
        """Ends running downloads; they go on next time."""
        with self._opening:
            self._closed = True
            if self._kit:
                self._kit.close()
                self._kit = None

    def rows(self, feature):
        return {row["id"]: row for row in self.kit.status(feature)}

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

    # ------------------------------------------------ what versions before kakunouko left

    def _bring(self, kit):
        """Take over what this app was given and installed before kakunouko, each of it once. Nothing is moved."""
        try:
            done = read_json(self.brought_path)
        except (OSError, ValueError):
            done = []
        before = len(done)

        def once(key, action):
            """`action` returns False when it could not be done now, e.g. because a disk is not connected; it is tried
            again next time."""
            if key not in done and action():
                done.append(key)

        for name, component in ((f"runtimes/h3-runtime-v0.14.1-{install.platform_id()}-cu130", RUNTIME_PACK),
                                ("engines/tela-v0.5.26", TELA_PACK), ("engines/ffmpeg-n8.1.4-18-g22b33bc196", FFMPEG_PACK)):
            folder = self.home / name
            if folder.is_dir():
                once(str(folder), lambda: kit.adopt(component, folder))

        old = self.home / "models.json"
        stored = read_json(old) if old.is_file() else {}
        root = stored.get("selected_root") or stored.get("root")
        if root:
            once(root, lambda: self._use_model_folder(kit, Path(root).expanduser().absolute()))
        for ident, path in stored.get("reference_files", {}).items():
            if ident in self.pinned:
                once(f"{ident}={path}", lambda: self._use_file(kit, ident, Path(path).expanduser()))

        sources = self.home / "download-sources.json"
        if sources.is_file():
            once(str(sources), lambda: self._use_mirrors(kit, read_json(sources)))
        if len(done) > before:
            core.write_json(self.brought_path, done)

    @staticmethod
    def _use_model_folder(kit, folder):
        if folder == Path(kit.locations()["models"][0]["path"]):
            return True
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        kit.set_location("models", folder)
        return True

    @staticmethod
    def _use_file(kit, ident, path):
        if not path.is_file():
            return False
        try:
            kit.choose_model(ident, path)
        except KitError:
            pass  # Another file than this version needs; the page offers to download or choose it.
        return True

    @staticmethod
    def _use_mirrors(kit, stored):
        models, packs, current = stored.get("models") or "", stored.get("runtime") or "", kit.mirrors()
        if "schema_version" not in stored and "modelscope.cn" in models:
            models = ""  # Up to 0.12.0 this was a preset with a fallback, not an address the user insists on.
        wanted = {"models": current.get("models") or models, "packs": current.get("packs") or packs}
        if any(wanted.values()):
            kit.set_mirrors(**wanted)
        return True

    def _find_other_places(self, kit):
        """Use models that other tools keep under another name in the same folders, instead of downloading them again."""
        missing = {row["id"] for feature in self.features for row in kit.status(feature)
                   if row["kind"] == "model" and row["state"] == "missing"}
        folders = [Path(row["path"]) for row in kit.locations()["models"] if row["connected"]] if missing else []
        for ident in missing:
            row = self.pinned[ident]
            file, name = row["files"][0], row["path"].rpartition("/")[2]
            for folder in folders:
                place = folder / "custom" / file["sha256"] / name
                if place.is_file() and place.stat().st_size == file["size"]:
                    kit.choose_model(ident, place)
                    break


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
        return dict(files=files, problem=problem, ready=all(row["status"] == "found" for row in files))

    def groups(self):
        """Optional weights for reference motion and reference video."""
        result = {}
        for group in setup.REFERENCE_GROUPS:
            files, _ = self.files(group)
            result[group] = dict(files=files, ready=all(row["status"] == "found" for row in files))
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
