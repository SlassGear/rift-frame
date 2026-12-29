"""Install a runtime pack on the host the way the app does, and boot ComfyUI without weights.

    python desktop/verify_runtime.py                 the published pack that this version pins
    python desktop/verify_runtime.py <pack>.json     a new pack: what `package.py runtime` wrote beside its parts
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import libkakunouko


def run(new):
    with tempfile.TemporaryDirectory(prefix="H3 runtime 匯入 ", ignore_cleanup_errors=True) as temporary:
        home = Path(temporary)
        # Nothing that another SG tool installed on this computer may stand in for the pack.
        os.environ.update(HOME=str(home), USERPROFILE=str(home), SLASSGEAR_HOME=str(home / "slassgear"))
        from rift_frame import generation, setup
        from rift_frame.studio import components, install, runtime
        if new:
            row, lock = json.loads(new.read_text(encoding="utf-8")), setup.components()
            lock["components"] = [row if (old["id"], old["platform"]) == (row["id"], row["platform"]) else old
                                  for old in lock["components"]]
            setup.COMPONENTS = home / "components.json"
            setup.COMPONENTS.write_text(json.dumps(lock), encoding="utf-8")
        found = components.Components(home / "app")
        implementation = Path(runtime.__file__).resolve().parents[2]
        try:
            if new:
                found.kit.import_bundle(new.parent)
            else:
                found.kit.install(components.RUNTIME)
            pack = components.RuntimePack(found)
            assert pack.ready()
            service = runtime.Runtime(home / "app", implementation, components.Models(found), pack)
            try:
                layout = service.layout()
                version = subprocess.check_output([layout.python, "-I", "-B", "-c",
                    "import torch, torchvision, pymatting; assert torch.version.cuda.startswith('13.'); print(torch.__version__)"], text=True).strip()
                tests = Path(__file__).resolve().parents[1] / "tests"
                # The tests import the worker and with it the client of kakunouko, which the pack does not have. Only
                # that one is lent: everything else must come from the pack.
                client = home / "client"
                shutil.copytree(Path(libkakunouko.__file__).parent, client / "libkakunouko")
                env = runtime.env_for(home / "app", implementation)
                env["PYTHONPATH"] = os.pathsep.join(filter(None, (env.get("PYTHONPATH"), str(client))))
                subprocess.run([layout.python, "-B", "-m", "unittest", "discover", "-s", str(tests),
                                "-p", "test_edge_finish.py", "-q"], check=True, env=env)
                state = service.ensure(cpu=True)
                nodes = generation.request(state["url"], "/object_info")
                assert {"MiniMaxH3ImageToVideo", "RiftFrameRawFrames", "RiftFrameReference"} <= nodes.keys()
                queue = generation.request(state["url"], "/queue")
                assert not (queue["queue_running"] or queue["queue_pending"])
            finally:
                service.close()
            # Other tools use the same folder, so running it must leave it as it was.
            state = found.rows(components.RUNTIME)[components.RUNTIME_PACK]
            assert state["state"] == "ready", state
            print(json.dumps({"scope": "CPU-only runtime install, edge finishing and launch, no model downloads or GPU inference",
                              "platform": install.platform_id(), "torch": version, "node_count": len(nodes)}))
        finally:
            found.close()


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(strict=True) if sys.argv[1:] else None)
