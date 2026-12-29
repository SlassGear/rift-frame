"""What sets several versions of a motion apart, for comparing them side by side in the app and on the command line."""
from . import cadence, keyframes, runtime
from .messages import Notice

MOST = 4


def seconds(frame):
    return round(frame / 24, 2)


def generation(p, source):
    """The settings a raw clip was generated with; empty for an imported one."""
    # A clip matted elsewhere is a copy of a generated one.
    while original := source.get("provenance", {}).get("derived_from"):
        try:
            source = p.artifact(original, "source")
        except ValueError:
            break
    origin = source.get("provenance", {})
    try:
        job = p.job(source["id"])
        spec = job["spec"] if job["kind"] == "h3" else None
    except (KeyError, ValueError):
        spec = None
    spec = spec or origin.get("shared_recipe")
    if not spec:
        return {}
    settings, labels = spec["settings"], {row["id"]: row["label"] for row in p.items("image")}

    def picture(row):
        return labels.get(row.get("id"), row["sha256"][:8]) if row else None
    motion = runtime.motion_summary(spec) or {}
    end = spec.get("end_reference")
    return {"seed": str(spec["seed"]), **{key: settings.get(key) for key in ("frames", "steps", "sampler", "scheduler", "denoise")},
            "canvas": f"{settings['width']}×{settings['height']}", "engine": origin.get("engine", "comfyui"),
            "background": origin.get("background") or spec.get("background"),
            "start": picture(spec.get("generation_reference") or spec.get("master")),
            "middle": [f"{picture(row)} @ {seconds(row['frame'])} s" for row in keyframes.placed(spec)] or None,
            "end": picture(end) if end else "start" if settings.get("anchor_end", True) else None,
            "design": picture(spec.get("identity_reference")), "motion_source": motion.get("kind", "text"),
            "prompt": spec.get("final_prompt") or spec.get("prompt")}


def finishing(render, played):
    options = render.get("options") or {}
    return {"loop": options.get("loop", True), "edge": options.get("max_edge_fit_error"),
            "finish": options.get("edge_finish", False), "stabilize": options.get("stabilize", False),
            "range": [options.get("start"), options.get("stop")] if {"start", "stop"} & options.keys() else None,
            "crop": options.get("crop"), "pivot": options.get("pivot"), "sizes": [row["size"] for row in render["variants"]],
            "repair": options.get("dark_edge_repair"), "regions": options.get("regions"),
            # Its own frame list: which frames, how long each, and the repaired ones.
            "played": {"frames": played["frames"]} if played["enabled"] and played["custom"] else None}


def versions(p, kind, ids):
    """Two to four raw clips or finished versions with the settings that are not the same in all of them."""
    if kind not in ("source", "render") or not isinstance(ids, list) or not 2 <= len(ids) <= MOST or len(set(ids)) != len(ids):
        raise Notice("compare.count", f"Choose 2 to {MOST} different versions to compare", {"max": MOST})
    rows = []
    for id in ids:
        row = p.artifact(id, kind)
        try:
            source = row if kind == "source" else p.artifact(row["source"], "source")
        except ValueError:
            source = None  # an imported result whose raw clip is gone
        values = generation(p, source) if source else {}
        if kind == "render":
            values["raw"] = ((source or {}).get("version") or {}).get("number")
            values.update({"finishing." + key: value for key, value in finishing(row, cadence.resolved(p, id)).items()})
        rows.append({"id": id, "values": values})
    keys = dict.fromkeys(key for row in rows for key in row["values"])
    differs = [key for key in keys if any(row["values"].get(key) != rows[0]["values"].get(key) for row in rows)]
    return {"differs": differs, "versions": [{"id": row["id"], "values": {key: row["values"].get(key) for key in differs}}
                                             for row in rows]}
