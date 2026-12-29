"""The middle and end pictures of a special motion: where they sit in time and in H3's canvas.

A card stores them as `keyframes: {middle: [{image, at}], end}`; without the field a motion works as it always has.
The start picture stays the card's `view_id`. `at` is a percentage of the clip, so changing the length keeps the timing,
or None to space the pictures evenly.
"""
from PIL import Image

from .. import core, reference
from .aw import chroma
from .messages import Notice
from .pixels import read_png

MAX_MIDDLE = 8
# Free border around the figures in thirty-seconds of the canvas; matting needs clean background at the edge.
MARGIN = 32


def middle_frames(middle, frames):
    """The H3 frame of every middle picture. desktop/ui/canvas-model.ts works out the same."""
    last, parts = frames - 1, len(middle) + 1
    found = [(2 * (index + 1) * last + parts) // (2 * parts) if row["at"] is None else (row["at"] * last + 50) // 100
             for index, row in enumerate(middle)]
    return [min(max(frame, 1), last - 1) for frame in found]


def clean(p, value, directional, check):
    """The stored form of a card's keyframes, or None when it has none."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"middle", "end"}:
        raise ValueError("Invalid keyframes")
    middle, end = value.get("middle", []), value.get("end", "")
    if (not isinstance(middle, list) or not isinstance(end, str)
            or any(not isinstance(row, dict) or set(row) != {"image", "at"} or not isinstance(row["image"], str)
                   or not row["image"] or not (row["at"] is None or type(row["at"]) is int and 1 <= row["at"] <= 99)
                   for row in middle)):
        raise ValueError("Invalid keyframes")
    if not middle and not end:
        return None
    if directional:
        raise ValueError("Walk and run have no middle or end pictures")
    if len(middle) > MAX_MIDDLE:
        raise Notice("keyframes.tooMany", f"A motion takes at most {MAX_MIDDLE} middle pictures", {"max": MAX_MIDDLE})
    for id in (*(row["image"] for row in middle), end):
        check(p, id)
    return {"middle": [{"image": row["image"], "at": row["at"]} for row in middle], "end": end}


def images(node):
    """Ids of the middle and end pictures of a card."""
    value = node.get("keyframes") or {}
    return [id for id in (*(row["image"] for row in value.get("middle", ())), value.get("end")) if id]


def without(node, gone):
    """The card without the middle and end pictures in `gone`."""
    if not (value := node.get("keyframes")):
        return node
    middle, end = [row for row in value["middle"] if row["image"] not in gone], "" if value["end"] in gone else value["end"]
    rest = {key: item for key, item in node.items() if key != "keyframes"}
    return {**rest, "keyframes": {"middle": middle, "end": end}} if middle or end else rest


def take_inputs(p, value, frames, check):
    """The frozen pictures of one take, still without their place in the canvas."""
    positions = middle_frames(value["middle"], frames)
    if any(after <= before for before, after in zip(positions, positions[1:])):
        raise Notice("keyframes.order", "Put the middle pictures in order, each at a later moment than the one before")
    result = {"poses": [{"frame": frame, "at": row["at"], **check(p, row["image"])} for frame, row in zip(positions, value["middle"])]}
    if value["end"]:
        result["end_reference"] = check(p, value["end"])
    return result


def placed(spec):
    """Middle pictures the user chose. Older takes also have pose guides, which had no place of their own."""
    return [row for row in spec.get("poses", ()) if "placement" in row]


def rows(spec):
    """Every middle picture and the end picture, each with its frame."""
    end = spec.get("end_reference")
    return [*placed(spec), *([{"frame": spec["settings"]["frames"] - 1, **end}] if end else [])]


def palettes(p, records):
    """Character colors of the given pictures. An opaque picture's own background would only confuse them."""
    found = []
    for row in records:
        with read_png(core.contained(p.root, row["path"])) as image:
            rgba = image.convert("RGBA")
        if reference.subject_bounds(rgba):
            found.append(chroma.master_colors(rgba))
    return found


def measure(root, record):
    path = core.contained(root, record["path"])
    if not path.is_file() or core.digest(path) != record["sha256"]:
        raise Notice("keyframes.changed", f"The recorded keyframe picture has changed: {record['path']}")
    with read_png(path) as image:
        return image.size, reference.subject_bounds(image)


def place_as_start(box, start, layout):
    """A picture drawn on the same sheet as the start keeps its size and offset, so a crouch stays low and a jump high."""
    height, (x0, y0, x1, y1) = layout["figure_height"], start
    scale = height / (y1 - y0)
    left = (layout["width"] - max(1, round((x1 - x0) * scale))) // 2
    return {"rule": "start", "crop": list(box),
            "size": [max(1, round((box[2] - box[0]) * scale)), max(1, round((box[3] - box[1]) * scale))],
            "position": [left + round((box[0] - x0) * scale), layout["ground"] - height + round((box[1] - y0) * scale)]}


def place_figure(box, layout):
    """A picture of another size stands on the shared floor at the shared height, or lower when it is too wide for that.
    It never changes the size of the rest of the motion."""
    wide, tall = box[2] - box[0], box[3] - box[1]
    scale = min(layout["figure_height"] / tall, 7 * min(layout["width"], layout["height"]) // 8 / wide)
    width, height = max(1, round(wide * scale)), max(1, round(tall * scale))
    return {"rule": "figure", "crop": list(box), "size": [width, height],
            "position": [(layout["width"] - width) // 2, layout["ground"] - height]}


def inside(placement, layout):
    margin = min(layout["width"], layout["height"]) // MARGIN
    return all(margin <= at and at + side <= limit - margin for at, side, limit in
               zip(placement["position"], placement["size"], (layout["width"], layout["height"])))


def shrink(layout, start, boxes):
    """Lower the shared figure height until everything drawn on the start's sheet fits the canvas."""
    height = layout["figure_height"]
    while height > 1 and not all(inside(place_as_start(box, start, {**layout, "figure_height": height}), layout)
                                 for box in boxes):
        height -= 1
    if height < min(layout["width"], layout["height"]) // 8:
        raise Notice("keyframes.tooFar", "A keyframe picture moves too far from the start picture to fit the canvas")
    return {**layout, "figure_height": height}


def frame_picture(image, placement):
    """The picture as H3 gets it, on a transparent canvas; "whole" leaves the file as it is."""
    tile = image.convert("RGBA").crop(tuple(placement["crop"])).resize(tuple(placement["size"]), Image.Resampling.NEAREST)
    result = Image.new("RGBA", tuple(placement["canvas"]))
    result.paste(tile, tuple(placement["position"]))
    return result


def framed_name(frame):
    return f"poses/{frame:03d}-input.png"


END_FILES = ("end.png", "end-input.png")


def freeze(root, attempt, record, name, framed):
    """Copy one picture into the task folder, and the framed one H3 gets beside it. Returns the file to send."""
    source = core.contained(root, record["path"])
    data = source.read_bytes()
    if core.digest(source) != record["sha256"]:
        raise ValueError("Frozen H3 keyframe picture has changed")
    local = attempt / name
    local.parent.mkdir(exist_ok=True)
    core.replace_bytes(local, data)
    placement = record.get("placement")
    if not placement or placement["rule"] == "whole":
        return local
    with read_png(local) as image:
        core.replace_bytes(attempt / framed, core.canonical_png(frame_picture(image, placement)))
    return attempt / framed


def sent_digests(frozen):
    """Digests of the pictures sent besides the start, for the task's receipt. Older pose guides are sent unframed."""
    files = {str(frame): core.digest(path) for frame, path in frozen["poses"].items()}
    return {"keyframe_inputs": {**files, **({"end": core.digest(frozen["end"])} if frozen["end"] else {})}} if (
        files or frozen["end"]) else {}


def sent_file(attempt, receipt, key, name, framed, sha256):
    """The picture a task sent for one keyframe, checked against its receipt."""
    recorded = receipt.get("keyframe_inputs", {}).get(key, sha256)
    path = core.contained(attempt, framed)
    path = path if path.is_file() else core.contained(attempt, name)
    if core.digest(path) != recorded:
        raise ValueError("Frozen H3 keyframe picture has changed")
    return path


def summary(spec):
    """The keyframes of a clip, for its provenance and exported metadata."""
    return [{key: row[key] for key in ("frame", "path", "sha256")} for row in rows(spec)]
