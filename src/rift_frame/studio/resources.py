"""Where the files that ship beside the code are, for every way Rift Frame is installed.

- desktop: `<bundle>/source` next to `skills`, `matting`, `cadence` and `bin`, which holds kakunouko;
- checkout: `src` next to `skills`;
- wheel: `<prefix>/share/rift-frame/` with `skills`, put there by pip or uv.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import sys

from .messages import Notice

APP, LEGACY_APP = "Rift Frame", "H3 Character Studio"


@dataclass(frozen=True)
class Resources:
    kind: str
    source: Path  # goes on PYTHONPATH
    skills: Path
    tools: Path | None = None  # holds `matting` and `cadence`
    checkout: Path | None = None


def locate(source=None, prefix=None):
    source = Path(source or Path(__file__).resolve().parents[2])
    root = source.parent
    if source.name == "source" and (root / "skills").is_dir():
        return Resources("desktop", source, root / "skills", root)
    if source.name == "src" and (root / "skills").is_dir():
        return Resources("checkout", source, root / "skills", checkout=root)
    # The worker needs nothing from here; `skill` says so itself when its folder is missing.
    return Resources("wheel", source, Path(prefix or sys.prefix) / "share/rift-frame/skills")


def refuse_program_folder(folder):
    """Called for a folder the user chooses for projects or models. One that is in use already goes on working."""
    here = locate()
    studio = here.source.parent
    if here.kind != "desktop" or studio.parent.name != "resources":
        return
    program, chosen = studio.parents[1], Path(os.path.realpath(folder))
    if any(place.exists() and place.samefile(program) for place in (chosen, *chosen.parents)):
        raise Notice("error.programFolder", f"{folder} is inside the program folder of Rift Frame, which an update or uninstall deletes "
                     f"with everything in it. Choose a folder outside {program}", {"path": str(folder), "program": str(program)})


def user_data():
    """The folder Electron keeps per-user application data in."""
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def default_home():
    """The desktop app's data folder, so projects, weights and settings are the same ones."""
    base = user_data()
    if not (base / APP).exists() and (base / LEGACY_APP).is_dir():
        # The desktop app moves that folder on its first start, unless the new one already exists.
        raise Notice("startup.legacyData", f"Your data is still in {base / LEGACY_APP}. Open the Rift Frame desktop app "
                     "once so that it moves the data, close it, then run this command again.", {"path": str(base / LEGACY_APP)})
    return base / APP / "workshop"
