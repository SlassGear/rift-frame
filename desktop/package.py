"""Native build-host packaging. The end-user app never runs uv, pip or git."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "src"))
from rift_frame.setup import PLUGIN
from rift_frame.workflow import COMFY_REVISION, NODE_REVISION

PYTHON_VERSION = "3.12.12"
KIT_LOCK = HERE / "kit.lock.json"
RUNTIME_PACK = "comfy-runtime-cu130"  # its id in data/components.json
MODELSCOPE = "https://modelscope.cn/models/winkidney/slassgear-components/resolve/master/"  # copies for mainland China
PACK_LIMIT = 1536 * 1024**2
OS = "windows" if sys.platform == "win32" else "linux"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(*args, **kw):
    return subprocess.run(list(map(str, args)), check=True, **kw)


def fetch_kit(folder):
    """The program that downloads and keeps models and packs, from its public release, checked by its hash."""
    lock = json.loads(KIT_LOCK.read_text(encoding="utf-8"))
    row, program = lock[OS], folder / ("kakunouko.exe" if OS == "windows" else "kakunouko")
    stamp = folder / "version.txt"
    if program.is_file() and stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == row["sha256"]:
        return program
    with urllib.request.urlopen(lock["url"] + row["file"], timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise ValueError(f"{row['file']} does not have the hash in {KIT_LOCK.name}")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as directory:
        archive, new = Path(directory) / row["file"], Path(directory) / "new"
        archive.write_bytes(data)
        shutil.unpack_archive(archive, new)
        for path in new.iterdir():
            path.replace(folder / path.name)  # Also while an app from this checkout runs the old one.
    stamp.write_text(row["sha256"] + "\n", encoding="utf-8")
    return program


def py(folder):
    return folder / ("python.exe" if OS == "windows" else "bin/python3")


def site(folder):
    return folder / ("Lib/site-packages" if OS == "windows" else "lib/python3.12/site-packages")


def managed_seed(uv, scratch):
    env = dict(os.environ, UV_PYTHON_INSTALL_DIR=str(scratch / "managed-python"))
    run(uv, "python", "install", PYTHON_VERSION, "--no-bin", env=env)
    seeds = [p for p in (scratch / "managed-python").glob(f"cpython-{PYTHON_VERSION}-*") if py(p).is_file()]
    if len(seeds) != 1:
        raise ValueError("Expected exactly one managed x64 Python seed")
    return seeds[0]


def python_tree(dest, seed, uv, lock, *, cache=None, gpu=False):
    shutil.copytree(seed, dest, symlinks=True)
    target = site(dest)
    if cache is not None:
        # Developer-only local wheel closure reuse. Release Actions use the checked-in locks.
        assert OS == "linux" and gpu
        shutil.copytree(cache, target, symlinks=False, dirs_exist_ok=True, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "*.pth", "asset_workbench*", "rift_frame*"))
        probe = "import torch, torchvision, numpy, PIL, yaml, pymatting; print(torch.__version__)"
        run(py(dest), "-I", "-B", "-c", probe)
    else:
        command = [uv, "pip", "install", "--target", target, "--python", py(dest), "--require-hashes", "--only-binary", ":all:", "-r", lock]
        run(*command)
    # Verify the copied interpreter owns its own runtime and doesn't resolve to the build machine's toolchain.
    prefix = subprocess.check_output([py(dest), "-I", "-B", "-c", "import sys; print(sys.prefix)"], text=True).strip()
    if Path(prefix).resolve() != dest.resolve():
        raise ValueError("Python seed is not relocatable")


def snapshot(dest, repo_url, revision, local, scratch):
    if local:
        source = local
    else:
        source = scratch / (dest.name + "-git")
        if not source.exists():
            run("git", "init", "-q", source)
            run("git", "-C", source, "fetch", "-q", "--depth=1", repo_url, revision)
            run("git", "-C", source, "checkout", "-q", "--detach", "FETCH_HEAD")
    actual = subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True).strip()
    if actual != revision:
        raise ValueError("Runtime source checkout does not match the pinned revision")
    dest.mkdir(parents=True)
    tar_path = scratch / (dest.name + "-source.tar")
    run("git", "-C", source, "archive", "--format=tar", "--output", tar_path, revision)
    with tarfile.open(tar_path, "r:") as tar:
        tar.extractall(dest, filter="data")
    tar_path.unlink()


def chunk(path, output, prefix):
    rows = []
    with path.open("rb") as source:
        while block := source.read(4 * 1024**2):
            index = len(rows) + 1
            name = f"{prefix}.tar.gz.part{index:02d}"
            hasher, size = hashlib.sha256(), 0
            with (output / name).open("wb") as part:
                while block:
                    part.write(block)
                    hasher.update(block)
                    size += len(block)
                    if size == PACK_LIMIT:
                        break
                    block = source.read(min(4 * 1024**2, PACK_LIMIT - size))
            rows.append(dict(name=name, size=size, sha256=hasher.hexdigest()))
    return rows


def make_desktop(args, stage, scratch, seed):
    python_tree(stage / "python", seed, args.uv, HERE / "locks/cpu.txt")
    shutil.copytree(REPO / "src/rift_frame", stage / "source/rift_frame", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    # Copied into ComfyUI at start; it keeps its own MIT license and never shares a process with source/.
    shutil.copytree(REPO / PLUGIN, stage / PLUGIN, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(REPO / "skills", stage / "skills")
    shutil.copytree(REPO / "third_party", stage / "licenses")
    for file in ("LICENSE", "LICENSE-VI.md", "THIRD_PARTY.md"):
        shutil.copyfile(REPO / file, stage / "licenses" / file)
    program = fetch_kit(HERE / "kit")
    (stage / "bin").mkdir()
    shutil.copy2(program, stage / "bin" / program.name)
    for name in ("LICENSE", "THIRD_PARTY.txt"):
        shutil.copyfile(program.parent / name, stage / "licenses" / f"kakunouko-{name}")
    for name, folder in web_tools(args):
        copy_web_tool(folder, stage / name)


def web_tools(args):
    return [(name, folder) for name, folder in (("matting", args.matting_tool), ("cadence", args.cadence_tool)) if folder]


def copy_web_tool(folder, target):
    """Copy a verified studio-manifest.json and its ZIP: the first-run copy of a tool that runs in its own window."""
    manifest = json.loads((folder / "studio-manifest.json").read_text(encoding="utf-8"))
    zip_path = folder / Path(manifest["zip"]).name
    if zip_path.stat().st_size != manifest["size"] or sha256(zip_path) != manifest["sha256"]:
        raise SystemExit(f"The ZIP in {folder} does not match studio-manifest.json")
    target.mkdir(parents=True)
    shutil.copyfile(folder / "studio-manifest.json", target / "studio-manifest.json")
    shutil.copyfile(zip_path, target / zip_path.name)
    return [(f"{target.name}/studio-manifest.json", sha256(target / "studio-manifest.json")),
            (f"{target.name}/{zip_path.name}", manifest["sha256"])]


def make_runtime(args, stage, scratch, seed):
    lock = HERE / "locks" / f"runtime-{OS}.txt"
    python_tree(stage / "python", seed, args.uv, lock, cache=args.site_cache, gpu=True)
    snapshot(stage / "sources/comfy", "https://github.com/Comfy-Org/ComfyUI.git", COMFY_REVISION, args.comfy, scratch)
    snapshot(stage / "sources/birefnet", "https://github.com/lldacing/ComfyUI_BiRefNet_ll.git", NODE_REVISION, args.birefnet, scratch)
    shutil.copyfile(lock, stage / "dependency-lock.txt")
    shutil.copyfile(REPO / "THIRD_PARTY.md", stage / "THIRD_PARTY.md")
    tag, platform = f"runtime-{args.version}", OS + "-x64"
    prefix = f"{RUNTIME_PACK}-{args.version}-{platform}"
    archive = scratch / (prefix + ".tar.gz")
    with tarfile.open(archive, "w:gz", compresslevel=1) as tar:
        for item in sorted(stage.iterdir()):
            tar.add(item, arcname=item.name)
    args.output.mkdir(parents=True, exist_ok=True)
    parts = chunk(archive, args.output, prefix)
    archive.unlink()
    # Replaces the entry of this platform in src/rift_frame/data/components.json once the release is public and the
    # parts are copied to ModelScope.
    row = dict(id=RUNTIME_PACK, version=args.version, platform=platform, kind="pack", license="GPL-3.0 and others",
               format="tar.gz", checks=[f"python/{py(Path()).as_posix()}", "sources/comfy/main.py",
                                        "sources/birefnet/birefnet/models/birefnet.py"],
               files=parts, sources=[dict(type="url", base=f"{MODELSCOPE}{RUNTIME_PACK}/{args.version}/"),
                                     dict(type="github", repo="SlassGear/rift-frame", tag=tag)])
    (args.output / (prefix + ".json")).write_text(json.dumps(row, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("kit", "desktop", "runtime"),
                        help="kit only fetches the kakunouko program into desktop/kit")
    parser.add_argument("--output", type=lambda p: Path(p).resolve())
    parser.add_argument("--cache", type=lambda p: Path(p).resolve())
    parser.add_argument("--version", help="Number of a new runtime pack, one above that in data/components.json")
    parser.add_argument("--seed", type=lambda p: Path(p).resolve(strict=True))
    parser.add_argument("--uv", default="uv")
    parser.add_argument("--comfy", type=Path)
    parser.add_argument("--birefnet", type=Path)
    parser.add_argument("--site-cache", type=Path)
    parser.add_argument("--matting-tool", type=lambda p: Path(p).resolve(strict=True),
                        help="Folder from Null Matte `pnpm build:studio` (output/studio)")
    parser.add_argument("--cadence-tool", type=lambda p: Path(p).resolve(strict=True),
                        help="Folder from Beat Cel `pnpm build:studio` (output/studio)")
    args = parser.parse_args()
    if args.kind == "kit":
        print(fetch_kit(HERE / "kit"))
        return
    if not args.output or not args.cache:
        parser.error("--output and --cache are required to build desktop resources or runtime packs")
    if args.kind == "runtime" and not (args.version or "").isdigit():
        parser.error("Give the runtime pack a --version such as 2")
    args.cache.mkdir(parents=True, exist_ok=True)
    seed = args.seed or managed_seed(args.uv, args.cache)
    if args.kind == "desktop" and args.output.exists():
        parser.error("Remove or move the old generated resources before staging")
    if args.kind == "desktop":
        args.output.parent.mkdir(parents=True, exist_ok=True)
    stage_parent = args.output.parent if args.kind == "desktop" else args.cache
    with tempfile.TemporaryDirectory(prefix="rift-frame-pack-", dir=stage_parent) as directory:
        stage = Path(directory) / "stage"
        stage.mkdir()
        if args.kind == "desktop":
            make_desktop(args, stage, args.cache, seed)
            stage.replace(args.output)
        else:
            make_runtime(args, stage, args.cache, seed)


if __name__ == "__main__":
    main()
