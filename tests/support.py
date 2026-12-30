"""Importing this gives the test process a home of its own: the model folders and their settings belong to all SG tools
on this computer. `SmallComponents` replaces what the app downloads with a few bytes."""
import atexit
import copy
import functools
import hashlib
import http.server
import io
import json
import os
from pathlib import Path
import shutil
import site
import tarfile
import tempfile
import threading
from unittest import mock
import zipfile

from rift_frame import setup
from rift_frame.studio import components, install

HOME = Path(tempfile.mkdtemp(prefix="rift-frame-tests-")).resolve()
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
# The tests may run with packages from the user's own folder.
os.environ["PYTHONUSERBASE"] = site.getuserbase()
os.environ.update(HOME=str(HOME), USERPROFILE=str(HOME), SLASSGEAR_HOME=str(HOME / "slassgear"))
for name in ("RIFT_FRAME_HOME", "RIFT_FRAME_APP", "RIFT_FRAME_TELA_ENGINE"):
    os.environ.pop(name, None)
# Also when the tests run against an installed wheel.
KIT = Path(__file__).resolve().parents[1] / "desktop/kit" / ("kakunouko.exe" if os.name == "nt" else "kakunouko")
if KIT.is_file():
    os.environ.setdefault("RIFT_FRAME_KAKUNOUKO", str(KIT))
os.environ.setdefault("RIFT_FRAME_TELA_GPU", "8.9 NVIDIA GeForce RTX 4070")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def archive(files, kind="tar.gz"):
    """The bytes of a pack without a folder at its top."""
    buffer = io.BytesIO()
    if kind == "zip":
        with zipfile.ZipFile(buffer, "w") as out:
            for name, data in files.items():
                out.writestr(name, data)
    else:
        with tarfile.open(fileobj=buffer, mode="w:" + kind.split(".")[1]) as out:
            for name, data in files.items():
                row = tarfile.TarInfo(name)
                row.size, row.mode = len(data), 0o755
                out.addfile(row, io.BytesIO(data))
    return buffer.getvalue()


class SmallComponents:
    """Mixin for a TestCase: call `small_components(root)` first in setUp.

    The lock keeps every id and feature of the real one; each file is a few bytes, and `self.served` holds them for a
    loopback server that stands in for GitHub, ModelScope and Hugging Face once `serve()` was called.
    """

    def small_components(self, root, *, h3=None):
        """`h3` maps ids to places; by default the four real ids are used."""
        self.user = Path(root) / "user"
        self.shared_models = self.user / "Models/shared"
        self.user.mkdir(parents=True)
        environment = mock.patch.dict(os.environ, HOME=str(self.user), USERPROFILE=str(self.user),
                                      SLASSGEAR_HOME=str(self.user / "slassgear"))
        environment.start()
        self.addCleanup(environment.stop)
        self.lock = copy.deepcopy(setup.components())
        self.served = {}
        packs = self.pack_contents()
        for row in self.lock["components"]:
            if row["kind"] == "model":
                self.pin_file(row, f"weights of {row['id']}".encode())
            elif row["platform"] == install.platform_id():
                self.pin_pack(row, archive(packs[row["id"]], row["format"]))
        if h3:
            sample = next(row for row in self.lock["components"] if row["kind"] == "model")
            old = next(row for row in self.lock["features"] if row["id"] == "h3")
            self.lock["components"] = [row for row in self.lock["components"] if row["id"] not in old["components"]]
            old["components"] = list(h3)
            for ident, place in h3.items():
                row = copy.deepcopy(sample)
                row.update(id=ident, path=place)
                for source in row["sources"]:
                    source["file"] = place
                self.pin_file(row, f"weights of {ident}".encode())
                self.lock["components"].append(row)
        self.lock_file = Path(root) / "components.json"
        self.write_lock()
        pinned = mock.patch.object(setup, "COMPONENTS", self.lock_file)
        pinned.start()
        self.addCleanup(pinned.stop)

    @staticmethod
    def pack_contents():
        windows = os.name == "nt"
        library = "bin/tela.dll" if windows else "lib/libtela.so"
        python = "python/python.exe" if windows else "python/bin/python3"
        return {
            "comfy-runtime-cu130": {python: b"python", "sources/comfy/main.py": b"comfy",
                                    "sources/birefnet/birefnet/models/birefnet.py": b"birefnet"},
            "tela": {library: b"official library", "assets/qwen2-tokenizer/vocab.json": b"{}"},
            "tela-rtx20": {library: b"library for RTX 20"},
            "ffmpeg-lgpl": {f"bin/{tool}": tool.encode() for tool in install.ffmpeg_tools()},
        }

    def pin_file(self, row, data):
        name = row["path"].rpartition("/")[2]
        row["files"] = [dict(name=name, size=len(data), sha256=sha256(data))]
        for source in row["sources"]:
            self.served[source["file"].rpartition("/")[2]] = data

    def pin_pack(self, row, data):
        """In as many parts as the real pack has."""
        count = len(row["files"])
        size = -(-len(data) // count)
        for number, file in enumerate(row["files"]):
            part = data[number * size:(number + 1) * size]
            file.update(size=len(part), sha256=sha256(part))
            self.served[file["name"]] = part

    def row(self, ident):
        return next(row for row in self.lock["components"]
                    if row["id"] == ident and row["platform"] in ("any", install.platform_id()))

    def write_lock(self):
        self.lock_file.write_text(json.dumps(self.lock), encoding="utf-8")

    def weights(self, folder, feature="h3", data=None):
        """Put the weights of one feature below `folder`, or others of the same size."""
        for model in setup.models(feature):
            path = Path(folder) / model["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            content = self.served[self.row(model["id"])["sources"][0]["file"].rpartition("/")[2]]
            path.write_bytes(content if data is None else (data * len(content))[:len(content)])

    def connect(self, home=None):
        found = components.Components(home or Path(self.lock_file).parent / "app")
        self.addCleanup(found.close)
        return found

    def serve(self, kit):
        """Let `kit` download from a loopback server; self.asked lists the names it was asked for."""
        self.asked = []
        handler = functools.partial(Handler, self)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        address = f"http://127.0.0.1:{server.server_address[1]}/"
        kit.set_mirrors(address, address)
        return address


class Handler(http.server.BaseHTTPRequestHandler):
    def __init__(self, case, *args):
        self.case = case
        super().__init__(*args)

    def do_GET(self):
        name = self.path.partition("?")[0].rpartition("/")[2]
        self.case.asked.append(name)
        data = self.case.served.get(name)
        if data is None:
            return self.send_error(404)
        start = int((self.headers.get("Range") or "bytes=0-")[6:].partition("-")[0])
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(data) - start))
        if start:
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        self.end_headers()
        self.wfile.write(data[start:])

    def log_message(self, *_):
        pass
