"""Private runtime, fixed upstream sources and verified model references."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import yaml
from . import core
from .workflow import COMFY_REVISION, NODE_REVISION, DATA

SOURCES = {
    "comfyui": ("https://github.com/Comfy-Org/ComfyUI.git", COMFY_REVISION),
    "birefnet": ("https://github.com/lldacing/ComfyUI_BiRefNet_ll.git", NODE_REVISION),
}


# Everything the app downloads, with the size and SHA-256 of every file. kakunouko reads it too.
COMPONENTS = DATA / "components.json"
# Optional weights: never part of H3 readiness, only of the features that use them.
REFERENCE_GROUPS = ("reference-motion", "reference-video")


def components():
    return json.loads(COMPONENTS.read_text(encoding="utf-8"))


def models(feature="h3"):
    """The weights of one feature: id, place below a model folder, size and SHA-256."""
    lock = components()
    wanted = next(row["components"] for row in lock["features"] if row["id"] == feature)
    return [dict(id=row["id"], path=row["path"], subdir=row["path"].partition("/")[0], license=row["license"],
                 size=row["files"][0]["size"], sha256=row["files"][0]["sha256"])
            for row in lock["components"] if row["id"] in wanted]


def model_root():
    return Path.home() / "Models" / "shared"


def model_path(root, row):
    return Path(root) / row["path"]


def verify_models(root, overrides=None):
    overrides = overrides or {}
    unknown = set(overrides) - {row["id"] for row in models()}
    if unknown:
        raise ValueError("Unknown model IDs: " + str(sorted(unknown)))
    result = {}
    for row in models():
        path = Path(overrides.get(row["id"], model_path(root, row))).expanduser().resolve(strict=True)
        if path.stat().st_size != row["size"] or core.digest(path) != row["sha256"]:
            raise ValueError("Model bytes or SHA-256 mismatch: " + row["id"])
        result[row["id"]] = str(path)
    return result


def download_models(root=None):
    """Download what is missing into the model folder of the SG tools, or into `root`, and return where everything is."""
    from libkakunouko import KitError
    from .studio import components as studio, resources  # Studio imports this module.
    from .studio.messages import Notice
    found = studio.Components(resources.default_home())
    try:
        kit = found.kit
        if root:
            kit.set_location("models", Path(root).expanduser())
            found.folder_chosen()
        last = None

        def progress(step):
            nonlocal last
            if (step["stage"], step.get("file")) != last:
                last = step["stage"], step.get("file")
                print(step["stage"], step.get("file", ""), step["bytes_total"], "bytes", file=sys.stderr, flush=True)

        found.install(studio.H3, progress)
        return {row["id"]: row["path"] for row in kit.status(studio.H3)}
    except KitError as error:
        raise Notice(error.key, str(error), error.values) from error
    finally:
        found.close()


def checkout(path, url, revision):
    path = Path(path)
    if path.exists():
        current = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
        changed = subprocess.check_output(["git", "-C", str(path), "status", "--porcelain"], text=True).strip()
        if current != revision or changed:
            raise ValueError("Source checkout differs; use a new runtime directory")
        return
    subprocess.run(["git", "clone", "--no-checkout", "--filter=blob:none", url, str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "checkout", "--detach", revision], check=True)


NODES = "data/custom_nodes/RiftFrame"
PLUGIN = "comfyui-rift-frame"


def plugin_source():
    """The separately licensed ComfyUI package: beside `src` in a checkout and `source` in the app, else in the wheel's share."""
    beside = Path(__file__).resolve().parents[2] / PLUGIN
    shared = Path(sys.prefix) / "share/rift-frame" / PLUGIN
    for folder in (beside, shared):
        if (folder / "__init__.py").is_file():
            return folder
    raise ValueError(f"This Rift Frame installation lacks its ComfyUI nodes ({shared}). Reinstall it.")


# Every offline bundle carries these, whatever else is inside. The MiniMax H3 license (section III) asks for its full
# text and a file named NOTICE with every copy of the weights.
BUNDLE_NOTICES = {"LICENSE": "LICENSE", "THIRD_PARTY.md": "THIRD_PARTY.md", "NOTICE": "third_party/minimax-h3-NOTICE",
                  "MiniMax-H3-LICENSE.txt": "third_party/minimax-h3-LICENSE"}


def write_notices(folder):
    """Put the licenses into an offline bundle and add them to its SHA256SUMS.txt."""
    folder, root, shared = Path(folder), Path(__file__).resolve().parents[2], Path(sys.prefix) / "share/rift-frame"
    for name, source in BUNDLE_NOTICES.items():
        # In the app they lie side by side in `licenses`.
        found = next((path for path in (root / "licenses" / Path(source).name, root / source, shared / source)
                      if path.is_file()), None)
        if not found:
            raise ValueError(f"This Rift Frame installation lacks {source}. Reinstall it.")
        shutil.copyfile(found, folder / name)
    add_sums(folder, BUNDLE_NOTICES)


def add_sums(folder, names):
    sums = Path(folder) / "SHA256SUMS.txt"
    rows = dict(reversed(line.split("  ", 1)) for line in sums.read_text(encoding="utf-8").splitlines())
    rows.update((name, core.digest(Path(folder) / name)) for name in names)
    sums.write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(rows.items())), encoding="utf-8", newline="\n")


def write_nodes(target):
    """Copy the nodes into ComfyUI's custom_nodes. ComfyUI then runs them without the application on its path."""
    target = Path(target)
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(plugin_source(), target, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def refresh_nodes(runtime, ignored=()):
    """Sources, dependencies and model paths stay as prepared; only the Studio node folder follows this release."""
    if ignored:
        raise ValueError(f"{runtime} is already prepared and {', '.join(ignored)} would be ignored. "
                         "Run prepare-runtime with only --runtime to update its Studio nodes, or prepare a new directory.")
    record = json.loads((runtime / "runtime.json").read_text())
    python = record.get("python", "")
    try:
        importable = subprocess.run([python, "-I", "-c", "import rift_frame"], capture_output=True).returncode == 0
    except OSError:
        importable = False
    if not importable:
        raise ValueError(f"{python or 'The runtime Python'} cannot import rift_frame. Install this release's wheel "
                         f"first: {python or '<runtime python>'} -m pip install --no-deps dist/rift_frame-*.whl")
    write_nodes(runtime / NODES)
    return dict(record, updated=[NODES])


def prepare(runtime, models_root, overrides=None, *, install_gpu=False, source_caches=None, wheelhouse=None):
    runtime = Path(runtime).absolute()
    if (runtime / "runtime.json").exists():
        return refresh_nodes(runtime, ignored=[name for name, given in (
            ("--models-dir", Path(models_root).expanduser() != model_root()), ("--model-files", overrides),
            ("--install-gpu", install_gpu), ("--source-caches", source_caches), ("--wheelhouse", wheelhouse)) if given])
    references = verify_models(models_root, overrides)
    runtime.mkdir(parents=True, exist_ok=True)
    source_caches = source_caches or {}
    for name, (url, revision) in SOURCES.items():
        destination = runtime / "sources" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if name in source_caches and not destination.exists():
            # Independent object database; no alternates, worktree edits or copied venv.
            subprocess.run(["git", "clone", "--no-hardlinks", "--no-checkout", str(Path(source_caches[name]).absolute()), str(destination)], check=True)
            subprocess.run(["git", "-C", str(destination), "remote", "set-url", "origin", url], check=True)
            subprocess.run(["git", "-C", str(destination), "checkout", "--detach", revision], check=True)
        checkout(destination, url, revision)
    python = runtime / "venv/bin/python"
    if install_gpu:
        subprocess.run([sys.executable, "-m", "venv", str(runtime / "venv")], check=True)
        pip = [str(python), "-m", "pip", "install", "--require-hashes", "--cache-dir", str(runtime / "cache/pip")]
        if wheelhouse:
            pip.extend(["--no-index", "--find-links", str(Path(wheelhouse).absolute())])
        else:
            pip.extend(["--extra-index-url", "https://download.pytorch.org/whl/cu130"])
        subprocess.run(pip + ["-r", str(DATA / "h3-linux-python312-cu130.lock")], check=True)
        # Caller provides the same built wheel in a separate explicit command.
    for name in ("input", "output", "temp", "user"):
        (runtime / name).mkdir(parents=True, exist_ok=True)
    write_nodes(runtime / NODES)
    paths = {}
    for row in models():
        if row["subdir"] != "toonout":
            paths[row["id"]] = {row["subdir"]: str(Path(references[row["id"]]).parent)}
    (runtime / "models.yaml").write_text(yaml.safe_dump(paths))
    (runtime / "launch.py").write_text("import runpy, sys\nsource = " + repr(str(runtime / "sources/comfyui")) +
        "\nsys.path.insert(0, source)\nsys.argv[0] = source + '/main.py'\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
    record = dict(schema_version=1, python=str(python), sources={name: str(runtime / "sources" / name) for name in SOURCES},
                  models=references, gpu_dependencies_installed=install_gpu, inference_verified=False)
    if not overrides:
        record["models_root"] = str(Path(models_root).expanduser().resolve())
    core.write_json(runtime / "runtime.json", record)
    return record


def launch(runtime, port=8197, python=None):
    runtime = Path(runtime).absolute()
    if not (runtime / "runtime.json").exists():
        raise ValueError("Prepare this runtime first")
    record = json.loads((runtime / "runtime.json").read_text())
    executable = str(Path(python).absolute()) if python else record["python"]
    command = [executable, "-I", str(runtime / "launch.py"), "--listen", "127.0.0.1", "--port", str(port),
        "--base-directory", str(runtime / "data"), "--input-directory", str(runtime / "input"),
        "--output-directory", str(runtime / "output"), "--temp-directory", str(runtime / "temp"),
        "--user-directory", str(runtime / "user"), "--database-url", "sqlite:///" + str(runtime / "user/comfyui.db"),
        "--extra-model-paths-config", str(runtime / "models.yaml"), "--disable-auto-launch",
        "--disable-all-custom-nodes", "--whitelist-custom-nodes", "RiftFrame", "--preview-method", "none",
        "--lowvram", "--reserve-vram", "1", "--fast-disk", "--disable-pinned-memory", "--cache-none"]
    return subprocess.call(command)
