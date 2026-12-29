"""Release check: the pinned FFmpeg installs and answers the calls tela makes for its first and last frames.

tela starts `ffprobe` and `ffmpeg` by name and ships neither; 0.4.0 failed on every Windows render
because of that. This runs on each release runner with the packaged Python, without a GPU.

    python desktop/verify_tela_tools.py
The folder has a Chinese name, like a Windows user folder can, and on Windows the C runtime that tela.dll shares
with Python must end up on UTF-8: with the system code page tela hands ffprobe a broken path.
"""
import ctypes
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image

from rift_frame.studio import components, tela


def main():
    with tempfile.TemporaryDirectory(prefix="h3-ffmpeg 角色-") as home:
        os.environ.update(HOME=home, USERPROFILE=home, SLASSGEAR_HOME=str(Path(home) / "slassgear"))
        found = components.Components(Path(home) / "app")
        try:
            found.kit.install(components.VIDEO_TOOLS)
            folder = components.TelaPack(found).tools_dir()
        finally:
            found.close()
        if not folder:
            raise SystemExit("The pinned FFmpeg tools did not install")
        tela.use_tools(folder)  # what tela_worker does before loading libtela
        if not tela.use_utf8_paths():
            raise SystemExit("The C runtime does not accept a UTF-8 locale")
        if os.name == "nt" and ctypes.CDLL("ucrtbase").___lc_codepage_func() != 65001:
            raise SystemExit("tela.dll would still spell paths in the system code page")
        picture = Path(home) / "frame.png"
        Image.new("RGB", (64, 48), (200, 10, 10)).save(picture)
        # Started by bare name, as tela does, so the lookup goes through this process's PATH.
        size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                               "stream=width,height", "-of", "csv=p=0", str(picture)],
                              capture_output=True, text=True, check=True).stdout.strip()
        if size != "64,48":
            raise SystemExit(f"ffprobe read {size!r}, expected 64,48")
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(picture), "-frames:v", "1", "-f", "rawvideo",
                              "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        if len(raw) != 64 * 48 * 3 or raw[:3] != bytes((200, 10, 10)):
            raise SystemExit(f"ffmpeg decoded {len(raw)} bytes starting {raw[:3]!r}")
        print("FFmpeg tools ready for tela:", ascii(str(folder)))  # a runner console may not have the Chinese name


if __name__ == "__main__":
    main()
