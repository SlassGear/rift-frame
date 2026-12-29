"""Take over what versions before kakunouko were given and had installed. Nothing is moved, changed or deleted.

Each item is taken over once, so that what the user changes afterwards stays. One that cannot be taken over now, e.g.
because its disk is not connected, is tried again at the next start and never keeps kakunouko from being used.
"""
from contextlib import contextmanager
import copy
import os
from pathlib import Path
import sys
import threading
import time

from libkakunouko import KitError

from .. import core, setup
from . import install
from .install import read_json

PACKS = ((f"runtimes/h3-runtime-v0.14.1-{install.platform_id()}-cu130", "comfy-runtime-cu130"),
         ("engines/tela-v0.5.26", "tela"), ("engines/ffmpeg-n8.1.4-18-g22b33bc196", "ffmpeg-lgpl"))
RUNTIME_PARTS = f"downloads/h3-runtime-v0.14.1-{install.platform_id()}-cu130"
MARKER = ".slassgear-folder.json"  # kakunouko puts it into every folder it uses
# Seconds to add a model folder. That waits while another SG tool moves files, and the app waits for this start.
WAIT = 5
TAKEN = ("ready", "unverified", "offline")  # The weights are there, or chosen on a disk that is away.
PAUSE = 10  # Seconds between two tries while another tool holds the folders.
EMPTY_MAY_BE_AWAY = os.name != "nt"  # On Windows the folder of a disk that is away does not exist.
# What systems leave in an otherwise empty folder; kakunouko does not count these and names with a dot either.
STRAY = {"lost+found", "desktop.ini", "thumbs.db", "system volume information", "$recycle.bin"}


def there(folder):
    """Whether a folder and its disk are there. A mount point without its disk is an empty folder."""
    try:
        names = [path.name for path in Path(folder).iterdir()]
    except OSError:
        return False
    return not EMPTY_MAY_BE_AWAY or any(not name.startswith(".") and name.lower() not in STRAY for name in names)


def device(path):
    return Path(path).stat().st_dev


def read(path, kind):
    try:
        value = read_json(path)
    except (OSError, ValueError):
        return kind()
    return value if isinstance(value, kind) else kind()


class Memory:
    """What kakunouko does not tell: `chosen`, the weights that this app chose and the user did not, and `refused`, the
    files that the user stopped using. Always read from the file, because a command may run beside the app."""

    def __init__(self, home):
        self.path, self.mutex = Path(home) / "chosen-models.json", threading.Lock()

    def get(self, name):
        value = read(self.path, dict).get(name)
        if not isinstance(value, dict):
            return {}
        if name == "refused":
            return {ident: paths for ident, paths in value.items() if isinstance(paths, list)}
        return {ident: row for ident, row in value.items() if isinstance(row, dict)
                and all(isinstance(row.get(key), str) for key in ("path", "folder"))}

    @contextmanager
    def change(self):
        with self.mutex:
            before = {name: self.get(name) for name in ("chosen", "refused")}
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
        self.done, self.late = read(self.done_path, list), False
        # Why the model folder of an earlier version cannot be used yet. Until then its weights are not downloaded again.
        self.waiting, self.next_try, self.mutex = None, 0, threading.RLock()

    def bring(self):
        with self.mutex:
            self.late = self.done_path.is_file()
            self.bring_all()

    def bring_all(self):
        for name, component in PACKS:
            folder = self.home / name
            if folder.is_dir():
                self.once(str(folder), lambda: self.kit.adopt(component, folder))
        stored = read(self.home / "models.json", dict)
        self.bring_folder(stored)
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

    def bring_folder(self, stored, wait=WAIT):
        root = stored.get("selected_root") or stored.get("root")
        if not isinstance(root, str) or root in self.done:
            self.waiting = None
            return
        folder, problem = Path(root).expanduser().absolute(), None

        def use():
            nonlocal problem
            if not there(folder):
                # A record without a chosen folder names the default one, which need not have been used at all.
                if stored.get("selected_root") or folder != setup.model_root():
                    problem = KitError("location.offline", f"The disk with {folder} is not connected. Connect it. If the folder "
                                       "was deleted, choose another model folder; until then its models are not downloaded "
                                       "again", {"folder": str(folder)})
                return False
            try:
                return self.use_folder(folder, wait)
            except (KitError, InterruptedError) as error:
                if isinstance(error, InterruptedError) or error.key == "store.busy":
                    problem = KitError("store.busy", "Another SG tool is downloading, moving or deleting content. Try again "
                                       "later", {"folder": str(folder)})
                raise

        self.once(root, use)
        self.waiting = None if self.chosen_instead(root) in self.done else problem

    @staticmethod
    def chosen_instead(root):
        return "another folder was chosen: " + root

    def folder_chosen(self):
        """The user chose a folder, so nothing waits for the earlier one; it is still read when it turns up."""
        with self.mutex:
            if self.waiting:
                stored = read(self.home / "models.json", dict)
                self.done.append(self.chosen_instead(stored.get("selected_root") or stored.get("root")))
                self.waiting = None
                self.attempt("chosen folder", lambda: core.write_json(self.done_path, self.done))

    def look_again(self):
        """Take the folder over once it can be used. Called whenever the app looks for missing weights, so it is quick."""
        if not self.waiting or time.monotonic() < self.next_try or not self.mutex.acquire(blocking=False):
            return
        try:
            self.late = True
            self.bring_folder(read(self.home / "models.json", dict), 1)
            if self.waiting and self.waiting.key == "store.busy":
                self.next_try = time.monotonic() + PAUSE
        finally:
            self.mutex.release()

    def use_folder(self, folder, wait=WAIT):
        # Only called for a folder that is there. It is never made: with its disk away that would be an empty folder on
        # another disk, and the real one, without the mark of that folder, would then count as not connected.
        places = self.kit.locations()["models"]
        if any(os.path.samefile(row["path"], folder) for row in places if Path(row["path"]).is_dir()):
            return True
        behind = False
        if self.late:
            states = self.states()
            if all(state in TAKEN for state in states.values()):
                away = [ident for ident, state in states.items() if state == "offline"]
                if not away:
                    return True  # The user did without this folder.
                if not any(self.fits(ident, folder / self.pinned[ident]["path"]) for ident in away):
                    return False  # It is not known yet whether something is missing.
                behind = True  # Used until the disk is back.
        # A folder that somebody chose, or that a tool already uses, goes on receiving what is new.
        first = places[0]
        used = behind or not first["default"] or not first["connected"] or (Path(first["path"]) / MARKER).is_file()
        end = time.monotonic() + wait
        for read_only in (True,) if used else (False, True):
            try:
                self.kit.call("locations.set", kind="models", path=os.path.abspath(folder), read_only=read_only,
                              cancelled=lambda: self.stopping() or time.monotonic() >= end)
                return True
            except KitError as error:
                if error.key not in ("location.notWritable", "location.fileTooLarge"):
                    raise
        return self.use_files_of(folder)

    def use_files_of(self, folder):
        """The weights in a folder that cannot become one of the model folders, e.g. on FAT32, each by itself."""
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
        """`folder` tells later whether a file that is gone was deleted or is on a disk that is away. It cannot tell for a
        file on another disk than its own, behind a link or a mount point."""
        path = os.path.abspath(path)
        same = device(path) == device(folder)
        self.kit.choose_model(ident, path)
        with self.memory.change() as value:
            value["chosen"][ident] = {"path": path, "folder": str(folder), "same_disk": same}

    def states(self):
        """The state of every model."""
        rows = {row["id"]: row for feature in self.features for row in self.kit.status(feature) if row["kind"] == "model"}
        self.memory.seen(rows)
        return {ident: row["state"] for ident, row in rows.items()}

    def forget_gone(self):
        """A choice made here blocks the download of that model for ever when its file is gone together with the folder it
        was in: to kakunouko that looks like a disk that is away."""
        gone = [ident for ident, row in self.memory.get("chosen").items()
                if row.get("same_disk") is True and not Path(row["path"]).exists() and there(row["folder"])]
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
