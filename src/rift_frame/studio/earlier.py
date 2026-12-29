"""Take over what versions before kakunouko were given and had installed. Nothing is moved, changed or deleted.

Each item is taken over once, so that what the user changes afterwards stays. One that cannot be taken over now, e.g.
because its disk is not connected, is tried again at the next start and never keeps kakunouko from being used.
"""
from contextlib import contextmanager
import copy
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

from libkakunouko import KitError

from .. import core
from . import install
from .install import read_json

PACKS = ((f"runtimes/h3-runtime-v0.14.1-{install.platform_id()}-cu130", "comfy-runtime-cu130"),
         ("engines/tela-v0.5.26", "tela"), ("engines/ffmpeg-n8.1.4-18-g22b33bc196", "ffmpeg-lgpl"))
RUNTIME_PARTS = f"downloads/h3-runtime-v0.14.1-{install.platform_id()}-cu130"
MARKER = ".slassgear-folder.json"  # kakunouko puts it into every folder it uses
# Seconds for one change of the model folders. It waits until no SG tool downloads, and the app waits for this start.
WAIT = 5
TAKEN = ("ready", "unverified", "offline")  # The weights are there, or chosen on a disk that is away.
EMPTY_MAY_BE_AWAY = os.name != "nt"  # On Windows the folder of a disk that is away does not exist.


def there(folder):
    """Whether a folder and its disk are there. A mount point without its disk is an empty folder."""
    try:
        return any(Path(folder).iterdir()) or not EMPTY_MAY_BE_AWAY
    except OSError:
        return False


def writable(folder):
    try:
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def read(path, kind):
    try:
        value = read_json(path)
    except (OSError, ValueError):
        return kind()
    return value if isinstance(value, kind) else kind()


class Memory:
    """What kakunouko does not tell: `chosen`, the weights that this app chose and the user did not, `refused`, the files
    that the user stopped using, and `order`, a change of the model folders that is half done. Always read from the file,
    because a command may run beside the app."""

    def __init__(self, home):
        self.path, self.mutex = Path(home) / "chosen-models.json", threading.Lock()

    def get(self, name):
        value = read(self.path, dict).get(name)
        return value if isinstance(value, dict) else {}

    @contextmanager
    def change(self):
        with self.mutex:
            before = {name: self.get(name) for name in ("chosen", "refused", "order")}
            after = copy.deepcopy(before)
            yield after
            if after != before:
                try:
                    core.write_json(self.path, after)
                except OSError as error:  # E.g. a full disk. What kakunouko was told still holds.
                    print(f"Not remembered: {error}", file=sys.stderr)

    def seen(self, rows):
        """A model that is used from another path was chosen again since, maybe in another tool."""
        chosen = self.get("chosen")
        if any(ident in chosen and row.get("path") not in (None, "", chosen[ident]["path"]) for ident, row in rows.items()):
            with self.change() as value:
                for ident, row in rows.items():
                    if row.get("path") and value["chosen"].get(ident, row)["path"] != row["path"]:
                        del value["chosen"][ident]

    def user_chose_folders(self):
        with self.change() as value:
            value["order"] = {}

    def user_chose(self, ident, path="", used=None):
        """`used` is the file in use until the user stopped using it."""
        with self.change() as value:
            own = value["chosen"].pop(ident, None)
            if path:
                value["refused"].pop(ident, None)
                return
            used = used or own and own["path"]
            if used and used not in value["refused"].setdefault(ident, []):
                value["refused"][ident].append(used)


class Earlier:
    def __init__(self, home, kit, pinned, features, memory, stopping=lambda: False):
        self.home, self.kit, self.pinned, self.features = Path(home), kit, pinned, features
        self.memory, self.stopping = memory, stopping
        self.done_path = self.home / "brought-to-kakunouko.json"
        self.done, self.late = read(self.done_path, list), self.done_path.is_file()

    def bring(self):
        for name, component in PACKS:
            folder = self.home / name
            if folder.is_dir():
                self.once(str(folder), lambda: self.kit.adopt(component, folder))
        stored = read(self.home / "models.json", dict)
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
        if key in self.done:
            return
        if self.attempt(key, action):
            self.done.append(key)
        elif self.done_path.is_file():
            return
        self.attempt(key, lambda: core.write_json(self.done_path, self.done))

    # ------------------------------------------------ weights

    def use_folder(self, folder):
        # It is never made: with its disk away that would be an empty folder on another disk, and the real one, without
        # the mark of that folder, would then count as not connected.
        if not there(folder):
            return False
        places = self.kit.locations()["models"]
        first, order = Path(places[0]["path"]), self.memory.get("order")
        if order:
            if order["folder"] == str(folder) and order["folder"] == str(first):
                if not there(order["first"]):
                    return False
                self.set_first(order["first"])
            self.remember_order({})
            places = self.kit.locations()["models"]
            first = Path(places[0]["path"])
        if any(os.path.samefile(row["path"], folder) for row in places if Path(row["path"]).is_dir()):
            return True
        if self.late:
            states = self.states()
            if all(state in TAKEN for state in states.values()):
                # The user did without this folder. With a disk away it is not known yet whether something is missing.
                return "offline" not in states.values()
        # A folder that somebody chose, or that a tool already uses, goes on receiving what is new.
        used = not places[0]["default"] or (first / MARKER).is_file()
        if used and not places[0]["connected"]:
            return False
        if used and not writable(first):
            return self.use_files_of(folder)
        if used:
            self.remember_order({"folder": str(folder), "first": str(first)})
        try:
            self.set_first(folder)
        except (KitError, InterruptedError) as error:
            self.remember_order({})
            if getattr(error, "key", "") in ("location.notWritable", "location.fileTooLarge"):
                return self.use_files_of(folder)
            raise
        if used:
            self.set_first(first)
            self.remember_order({})
        return True

    def set_first(self, folder):
        end = time.monotonic() + WAIT
        self.kit.call("locations.set", kind="models", path=os.path.abspath(folder), keep=True,
                      cancelled=lambda: self.stopping() or time.monotonic() >= end)

    def remember_order(self, order):
        """A folder can only be added in front, so the one that was there is put back by a second change."""
        with self.memory.change() as value:
            value["order"] = order

    def use_files_of(self, folder):
        """The weights in a folder that cannot become one of the model folders, each by itself."""
        states = self.states()
        for ident, state in states.items():
            path = folder / self.pinned[ident]["path"]
            if state not in TAKEN and self.fits(ident, path):
                self.choose(ident, path, folder)
        return True

    def use_file(self, ident, path):
        if self.states()[ident] in TAKEN:
            return True  # Perhaps the user chose another one since.
        if not path.is_file():
            return False
        if self.fits(ident, path):
            self.choose(ident, path, path.parent)
        return True  # Another file than this version needs; the page offers to download or choose it.

    def fits(self, ident, path):
        """Whether a file may be used without asking."""
        return (path.is_file() and path.stat().st_size == self.pinned[ident]["files"][0]["size"]
                and os.path.abspath(path) not in self.memory.get("refused").get(ident, ()))

    def choose(self, ident, path, folder):
        """`folder` tells later whether a file that is gone was deleted or is on a disk that is away."""
        path = os.path.abspath(path)
        self.kit.choose_model(ident, path)
        with self.memory.change() as value:
            value["chosen"][ident] = {"path": path, "folder": str(folder)}

    def states(self):
        """The state of every model."""
        rows = {row["id"]: row for feature in self.features for row in self.kit.status(feature) if row["kind"] == "model"}
        self.memory.seen(rows)
        return {ident: row["state"] for ident, row in rows.items()}

    def forget_gone(self):
        """A choice made here whose file was deleted would block the download of that model for ever."""
        gone = [ident for ident, row in self.memory.get("chosen").items()
                if not Path(row["path"]).exists() and there(row["folder"])]
        if not gone:
            return
        states = self.states()
        for ident in gone:
            if ident not in self.memory.get("chosen"):
                continue  # The states showed that another file was chosen.
            if states.get(ident) == "offline":
                self.kit.choose_model(ident)
            with self.memory.change() as value:
                value["chosen"].pop(ident, None)

    def find_other_places(self):
        """Use models that other tools keep under another name in the same folders, instead of downloading them again."""
        missing = [ident for ident, state in self.states().items() if state == "missing"]
        folders = [Path(row["path"]) for row in self.kit.locations()["models"] if row["connected"]] if missing else []
        for ident in missing:
            row = self.pinned[ident]
            name = row["path"].rpartition("/")[2]
            for folder in folders:
                place = folder / "custom" / row["files"][0]["sha256"] / name
                if self.fits(ident, place):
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
    """Install the runtime from the parts that 0.14.1 had downloaded, when all of them are there. When that fails, the
    download does it, unless it would fail as well, for lack of space or of a usable folder."""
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
        if error.key == "disk.full" or error.key.startswith("location."):
            raise
