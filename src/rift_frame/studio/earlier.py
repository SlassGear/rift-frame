"""Take over what versions before kakunouko were given and had installed. Nothing is moved, changed or deleted.

Each item is taken over once, so that what the user changes afterwards stays. One that cannot be taken over now, e.g.
because its disk is not connected, is tried again at the next start and never keeps kakunouko from being used.
"""
import os
from pathlib import Path
import sys
import tempfile

from libkakunouko import KitError

from .. import core
from . import install
from .install import read_json

PACKS = ((f"runtimes/h3-runtime-v0.14.1-{install.platform_id()}-cu130", "comfy-runtime-cu130"),
         ("engines/tela-v0.5.26", "tela"), ("engines/ffmpeg-n8.1.4-18-g22b33bc196", "ffmpeg-lgpl"))
RUNTIME_PARTS = f"downloads/h3-runtime-v0.14.1-{install.platform_id()}-cu130"
MARKER = ".slassgear-folder.json"  # kakunouko puts it into every folder it uses


def there(folder):
    """Whether a folder and its disk are there. A mount point without its disk is an empty folder."""
    try:
        return any(Path(folder).iterdir())
    except OSError:
        return False


def writable(folder):
    try:
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


class Earlier:
    def __init__(self, home, kit, pinned, features):
        self.home, self.kit, self.pinned, self.features = Path(home), kit, pinned, features
        self.done_path, self.chosen_path = self.home / "brought-to-kakunouko.json", self.home / "chosen-models.json"
        self.done, self.chosen = self.read(self.done_path, list), self.read(self.chosen_path, dict)

    @staticmethod
    def read(path, kind):
        try:
            value = read_json(path)
        except (OSError, ValueError):
            return kind()
        return value if isinstance(value, kind) else kind()

    def bring(self):
        for name, component in PACKS:
            folder = self.home / name
            if folder.is_dir():
                self.once(str(folder), lambda: self.kit.adopt(component, folder))
        stored = self.read(self.home / "models.json", dict)
        root = stored.get("selected_root") or stored.get("root")
        if root:
            self.once(root, lambda: self.use_folder(Path(root).expanduser().absolute()))
        files = stored.get("reference_files")
        for ident, path in (files if isinstance(files, dict) else {}).items():
            if ident in self.pinned:
                self.once(f"{ident}={path}", lambda: self.use_file(ident, Path(path).expanduser().absolute()))
        sources = self.home / "download-sources.json"
        if sources.is_file():
            self.once(str(sources), lambda: self.use_mirrors(read_json(sources)))
        self.attempt("chosen files", self.forget_gone)
        self.attempt("model folders", self.find_other_places)

    @staticmethod
    def attempt(what, action):
        try:
            return action()
        except Exception as error:  # Whatever is wrong with one item, the others and the kit still work.
            print(f"Not taken over now: {what}: {type(error).__name__}: {error}", file=sys.stderr)
            return False

    def once(self, key, action):
        """`action` returns False when it could not be done now."""
        if key not in self.done and self.attempt(key, action):
            self.done.append(key)
            self.attempt(key, lambda: core.write_json(self.done_path, self.done))

    # ------------------------------------------------ weights

    def use_folder(self, folder):
        # It is never made: with its disk away that would be an empty folder on another disk, and the real one, without
        # the mark of that folder, would then count as not connected.
        if not there(folder):
            return False
        places = self.kit.locations()["models"]
        if any(os.path.samefile(row["path"], folder) for row in places if Path(row["path"]).is_dir()):
            return True
        first = Path(places[0]["path"])
        # A folder that somebody chose, or that a tool already uses, goes on receiving what is new.
        used = not places[0]["default"] or (first / MARKER).is_file()
        if used and not places[0]["connected"]:
            return False
        if used and not writable(first):
            return self.use_files_of(folder)
        try:
            self.kit.set_location("models", folder)
        except KitError as error:
            if error.key in ("location.notWritable", "location.fileTooLarge"):
                return self.use_files_of(folder)
            raise
        if used:
            self.kit.set_location("models", first)
        return True

    def use_files_of(self, folder):
        """The weights in a folder that cannot become one of the model folders, each by itself."""
        states = self.states()
        for ident, row in self.pinned.items():
            if row["kind"] != "model" or states.get(ident) in ("ready", "unverified"):
                continue
            path = folder / row["path"]
            if self.right_size(ident, path):
                self.choose(ident, path, folder)
        return True

    def use_file(self, ident, path):
        if not path.is_file():
            return False
        if self.right_size(ident, path):
            self.choose(ident, path, path.parent)
        return True  # Another file than this version needs; the page offers to download or choose it.

    def right_size(self, ident, path):
        return path.is_file() and path.stat().st_size == self.pinned[ident]["files"][0]["size"]

    def choose(self, ident, path, folder):
        """`folder` tells later whether a file that is gone was deleted or is on a disk that is away."""
        self.kit.choose_model(ident, path)
        self.chosen[ident] = {"path": str(path), "folder": str(folder)}
        core.write_json(self.chosen_path, self.chosen)

    def states(self):
        return {row["id"]: row["state"] for feature in self.features for row in self.kit.status(feature)}

    def forget_gone(self):
        """A choice made here whose file was deleted would block the download of that model for ever."""
        states = None
        for ident, row in list(self.chosen.items()):
            if Path(row["path"]).exists() or not there(row["folder"]):
                continue
            states = states or self.states()
            if states.get(ident) == "offline":
                self.kit.choose_model(ident)
            del self.chosen[ident]
            core.write_json(self.chosen_path, self.chosen)

    def find_other_places(self):
        """Use models that other tools keep under another name in the same folders, instead of downloading them again."""
        states = self.states()
        missing = [ident for ident, row in self.pinned.items() if row["kind"] == "model" and states.get(ident) == "missing"]
        folders = [Path(row["path"]) for row in self.kit.locations()["models"] if row["connected"]] if missing else []
        for ident in missing:
            row = self.pinned[ident]
            name = row["path"].rpartition("/")[2]
            for folder in folders:
                place = folder / "custom" / row["files"][0]["sha256"] / name
                if self.right_size(ident, place):
                    self.choose(ident, place, folder)
                    break

    # ------------------------------------------------ downloads

    def use_mirrors(self, stored):
        models, packs, current = stored.get("models") or "", stored.get("runtime") or "", self.kit.mirrors()
        if "schema_version" not in stored and "modelscope.cn" in models:
            models = ""  # Up to 0.12.0 this was a preset with a fallback, not an address the user insists on.
        wanted = {"models": current.get("models") or models, "packs": current.get("packs") or packs}
        if any(wanted.values()):
            self.kit.set_mirrors(**wanted)
        return True


def import_parts(home, kit, pinned, progress=None, cancelled=None):
    """Install the runtime from the parts that 0.14.1 had downloaded, when all of them are there. A part that turns out
    to be damaged is left to the download."""
    folder = Path(home) / RUNTIME_PARTS
    try:
        for file in pinned["files"]:
            if (folder / file["name"]).stat().st_size != file["size"]:
                return
    except OSError:
        return
    try:
        kit.import_bundle(folder, progress, cancelled)
    except KitError as error:
        if error.key not in ("bundle.damaged", "pack.incomplete"):
            raise
