"""Which engine renders, what GPU there is, and small helpers for files."""
import functools
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import urllib.parse

from .. import core
from .messages import Notice

RELEASE = "v0.15.2"
# Seconds between tries when Windows refuses a file; a virus scan usually lets go within a few of them.
DENIED_WAITS = (0.5, 1, 2, 3, 4)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def platform_id():
    if platform.machine().lower() not in ("amd64", "x86_64") or platform.system() not in ("Linux", "Windows"):
        raise ValueError("This preview supports Linux and Windows x64")
    return platform.system().lower() + "-x64"


def interpreter(root):
    return root / "python" / ("python.exe" if os.name == "nt" else "bin/python3")


def fingerprint(path):
    info = path.stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def check_stop(cancelled):
    if cancelled():
        raise InterruptedError("Installation stopped")


def when_allowed(action, folder, home, cancelled):
    """Run `action`, waiting while the system refuses a file inside `folder`; security software does this to
    freshly unpacked programs, briefly while it scans them or for good. A lasting refusal names the folder to trust."""
    for wait in (*DENIED_WAITS, None):
        try:
            return action()
        except PermissionError as error:
            # Other refusals are not about this folder.
            if not error.filename or not Path(error.filename).is_relative_to(folder):
                raise
            if wait is None:
                raise Notice("setup.denied", str(error), {"file": Path(error.filename).name, "folder": str(home)}) from error
        until = time.monotonic() + wait
        while (left := until - time.monotonic()) > 0:
            check_stop(cancelled)
            time.sleep(min(left, 0.2))


ENGINES = ("comfyui", "tela", "api")
API_PROVIDERS = ("minimax", "minimax-global", "modelscope", "custom")
API_ADDRESS = "http://127.0.0.1:8289"
LOOPBACK = ("127.0.0.1", "localhost", "::1")
VRAM_BUDGETS = ("auto", "3gb", "4gb", "6gb", "8gb", "10gb", "12gb", "16gb", "24gb")
# tela keeps DiT weights in host memory sized from physical RAM; a lower limit streams the rest from disk.
RAM_BUDGETS = {"auto": None, "16gb": 16384, "8gb": 8192}


def local_address(text):
    """The address of an H3 service on this computer, rebuilt from its parts so nothing else in the text survives."""
    text = text.strip() if isinstance(text, str) else ""
    try:
        parts = urllib.parse.urlsplit(text if "://" in text else "http://" + text)
        host, port = parts.hostname, parts.port
    except ValueError:
        host = port = None
    if not host or port == 0 or parts.scheme not in ("http", "https") or parts.path not in ("", "/") \
            or parts.query or parts.fragment or "@" in parts.netloc:
        raise Notice("api.addressInvalid", f"Enter only the service's address and port, such as {API_ADDRESS}",
                     {"example": API_ADDRESS})
    if host not in LOOPBACK:
        # The key and the character's pictures would leave this computer, over plain HTTP in most setups.
        raise Notice("api.addressNotLocal", f"{host} is not this computer. The key and pictures are sent to this address, so "
                     "only 127.0.0.1, localhost and [::1] are allowed", {"host": host})
    return f"{parts.scheme}://{f'[{host}]' if ':' in host else host}" + (f":{port}" if port else "")


class EngineChoice:
    """Which engine renders H3 clips. ToonOut and native ComfyUI always use the H3 runtime pack."""

    def __init__(self, home):
        self.path = Path(home) / "engine.json"

    def get(self):
        stored = read_json(self.path) if self.path.exists() else {}
        engine = stored.get("engine") if stored.get("engine") in ENGINES else "comfyui"
        budget = stored.get("vram_budget") if stored.get("vram_budget") in VRAM_BUDGETS else "auto"
        # Sparse attention is faster but no longer follows ComfyUI's dense attention, so it is opt-in.
        # Limits default to auto, the fastest choice; tela sizes itself from free VRAM and, above 20 GiB of RAM, from
        # this machine's memory (smaller machines get the 8 GB plan, see tela.auto_host_ram).
        ram = stored.get("ram_budget") if stored.get("ram_budget") in RAM_BUDGETS else "auto"
        try:
            address = local_address(stored.get("api_address"))
        except Notice:
            address = API_ADDRESS
        return {"engine": engine, "vram_budget": budget, "ram_budget": ram, "spark": stored.get("spark") is True,
                "api_provider": stored.get("api_provider") if stored.get("api_provider") in API_PROVIDERS else "minimax",
                "api_address": address,  # of the custom service
                # ModelScope only reads public pictures; nothing is published before the user agreed to that.
                "api_publish": stored.get("api_publish") is True}

    def set(self, engine=None, vram_budget=None, spark=None, ram_budget=None, api_provider=None, api_publish=None,
            api_address=None):
        value = self.get()
        if engine is not None:
            if engine not in ENGINES:
                raise ValueError("Choose a listed H3 engine")
            value["engine"] = engine
        if vram_budget is not None:
            if vram_budget not in VRAM_BUDGETS:
                raise ValueError("Choose a listed VRAM limit")
            value["vram_budget"] = vram_budget
        if ram_budget is not None:
            if ram_budget not in RAM_BUDGETS:
                raise ValueError("Choose a listed memory limit")
            value["ram_budget"] = ram_budget
        if spark is not None:
            if type(spark) is not bool:
                raise ValueError("Spark must be on or off")
            value["spark"] = spark
        if api_provider is not None:
            if api_provider not in API_PROVIDERS:
                raise ValueError("Choose a listed H3 service")
            value["api_provider"] = api_provider
        if api_publish is not None:
            if type(api_publish) is not bool:
                raise ValueError("Publishing pictures must be on or off")
            value["api_publish"] = api_publish
        if api_address is not None:
            value["api_address"] = local_address(api_address)
        core.write_json(self.path, value)
        return value


def ffmpeg_tools():
    suffix = ".exe" if os.name == "nt" else ""
    return ("ffmpeg" + suffix, "ffprobe" + suffix)


def find_gpu():
    fixed = os.environ.get("RIFT_FRAME_TELA_GPU")
    if fixed is None:
        return driver_gpu()
    cc, _, name = fixed.partition(" ")
    return dict(name=name, cc=round(float(cc) * 10)) if name else None


@functools.cache
def driver_gpu():
    try:
        result = subprocess.run([sys.executable, "-m", "rift_frame.studio.tela_worker", "--gpu"],
                                capture_output=True, encoding="utf-8", errors="replace", timeout=20,
                                env=dict(os.environ, PYTHONUTF8="1", PYTHONPATH=str(Path(__file__).resolve().parents[2])),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(result.stdout.splitlines()[-1])["gpu"]
    except (OSError, subprocess.SubprocessError, ValueError, LookupError):
        return None
