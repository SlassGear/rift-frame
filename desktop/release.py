"""Release chores that must not be done by hand; docs/releasing.md says when to run each.

    python desktop/release.py bump 0.15.0
    python desktop/release.py offline --models PREVIOUS_MODELS_DIR --output NEW_DIR

`offline` downloads the release of this checkout's version with `gh`.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.request

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path[:0] = [str(HERE), str(REPO / "src")]

GITHUB = "SlassGear/rift-frame"
WEB_TOOLS = {"matting": "https://slassgear.com/apps/matting/", "cadence": "https://slassgear.com/apps/cadence/"}
# Every place that names the version: file, pattern around it, how often it occurs.
PLACES = (
    ("pyproject.toml", r'(?m)^(version = ")([\d.]+)(")', 1),
    ("src/rift_frame/__init__.py", r'(__version__ = ")([\d.]+)(")', 1),
    ("src/rift_frame/studio/install.py", r'(?m)^(RELEASE = "v)([\d.]+)(")', 1),
    ("desktop/package.json", r'(?m)^(  "version": ")([\d.]+)(")', 1),
    ("desktop/package-lock.json", r'("name": "rift-frame-desktop",\s+"version": ")([\d.]+)(")', 2),
)


def versions():
    """The version named at each place, so a test can require that they agree."""
    found = {}
    for name, pattern, count in PLACES:
        rows = [match[1] for match in re.findall(pattern, (REPO / name).read_text(encoding="utf-8"))]
        if len(rows) != count:
            raise SystemExit(f"{name}: expected {count} version(s), found {len(rows)}")
        found[name] = rows
    return found


def current():
    return versions()["pyproject.toml"][0]


def replace(name, pattern, value):
    path = REPO / name
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(pattern, lambda m: m[1] + value + m[3], text), encoding="utf-8", newline="\n")


def bump(args):
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        raise SystemExit("Give a version such as 0.15.0")
    versions()
    for name, pattern, _ in PLACES:
        replace(name, pattern, args.version)
    print("Version is now", args.version)


def gh(*args):
    subprocess.run(["gh", *args, "-R", GITHUB], check=True)


def fetch(tag, folder, *names):
    """Download release assets that are not in `folder` yet."""
    folder.mkdir(parents=True, exist_ok=True)
    missing = [name for name in names if not (folder / name).is_file()]
    if missing:
        gh("release", "download", tag, "--dir", str(folder), *(part for name in missing for part in ("--pattern", name)))


def place(source, target):
    """Hard links keep the folder from doubling the weights on the same disk."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, target)
    except OSError as error:
        # Btrfs subvolumes and other disks refuse hard links (EXDEV); say so before a long full copy.
        print(f"Copying {source.name} ({source.stat().st_size / 1e9:.1f} GB): cannot hard-link ({error.strerror})", flush=True)
        shutil.copyfile(source, target)


def web_tool(url, folder):
    folder.mkdir(parents=True, exist_ok=True)

    def get(name):
        with urllib.request.urlopen(url + name, timeout=60) as response:
            (folder / name).write_bytes(response.read())

    get("studio-manifest.json")
    get(Path(json.loads((folder / "studio-manifest.json").read_text(encoding="utf-8"))["zip"]).name)
    return folder  # package.py checks the ZIP against the manifest


def fill_bundle(bundle, version, models=None, features=(), platform="windows-x64"):
    """What the app imports, with every file checked against data/components.json. It can be stopped and run again."""
    from libkakunouko import Kit
    from package import fetch_kit
    from rift_frame import setup

    for row in setup.components()["components"]:
        source, target = row["kind"] == "model" and models and models / row["path"], bundle / "models" / row.get("path", "")
        if source and source.is_file() and not target.exists():
            place(source, target)
    last = None

    def show(step):
        nonlocal last
        if (step["stage"], step.get("file")) != last:
            last = step["stage"], step.get("file")
            print(*last, flush=True)

    with Kit(fetch_kit(HERE / "kit"), setup.COMPONENTS, version) as kit:
        kit.create_bundle(bundle, list(features), platform=platform, progress=show)
    setup.write_notices(bundle)


def offline(args):
    """The Windows folder shared on Quark: the installer beside rift-frame-offline/ with everything Studio imports."""
    from package import copy_web_tool
    from rift_frame import setup

    version, out, cache = current(), args.output, args.cache / current()
    installer, bundle = f"Rift-Frame-{version}-win-x64.exe", out / "rift-frame-offline"
    fetch("v" + version, cache, installer)
    # Folders and settings of the tools on this computer stay out of it.
    os.environ["SLASSGEAR_HOME"] = str(cache / "slassgear")
    fill_bundle(bundle, version, args.models)
    for name, url in WEB_TOOLS.items():
        shutil.rmtree(bundle / name, ignore_errors=True)
        setup.add_sums(bundle, [path for path, _ in copy_web_tool(web_tool(url, cache / name), bundle / name)])
    shutil.copyfile(HERE / "offline-readme.txt", bundle / "说明.txt")
    if not (out / installer).exists():
        place(cache / installer, out / installer)
    files = [path for path in out.rglob("*") if path.is_file()]
    print(f"{out}: {len(files)} files, {sum(path.stat().st_size for path in files)} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    command = sub.add_parser("bump", help="Write a new version everywhere")
    command.add_argument("version")
    command.set_defaults(run=bump)
    command = sub.add_parser("offline", help="Build the Windows offline folder")
    command.add_argument("--models", type=lambda p: Path(p).expanduser().resolve(strict=True),
                         help="Folder with weights, e.g. of the previous offline folder; what it lacks is downloaded")
    command.add_argument("--output", required=True, type=lambda p: Path(p).expanduser().resolve())
    command.set_defaults(run=offline)
    for command in sub.choices.values():
        command.add_argument("--cache", type=lambda p: Path(p).expanduser().resolve(),
                             default=Path.home() / "agent-tmp/rift-frame/release", help="Downloads, kept between tries")
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
