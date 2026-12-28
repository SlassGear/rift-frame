"""Palette post-processing: a project-wide, non-destructive colour pass over finished sprites.

The pixel step keeps its own sampling and edges. This pass only recolours: it maps every sprite colour to a
character palette (with user rules first), then restores small accent colours (blush, eyes, gems) in cells where
the original-resolution frame shows them clearly. Outline-dark colours are never overwritten nor inserted.
"""
from collections import deque
import copy
import hashlib
import json

import numpy as np

SCHEMA = 1
VERSION = "palette-post-1"

EXTRACT_LIMITS = {
    "accent_share": (0.001, 0.1), "accent_dist": (4.0, 40.0), "hue_dist": (2.0, 30.0), "hue_deg": (5.0, 90.0),
    "min_chroma": (0.0, 0.3), "accent_slots": (0.0, 0.5), "fringe_px": (0, 8), "fringe_ratio": (0.3, 1.0),
}
MAPPING_LIMITS = {
    "lightness_weight": (0.5, 3.0), "accent_cover": (0.1, 0.9), "outline_lightness": (0.0, 0.7),
    "merge_threshold": (0.0, 30.0), "protect_share": (0.0, 0.2), "accent_radius": (2.0, 30.0),
    "despill_max_px": (1, 64), "temporal_motion_max": (0.5, 15.0), "temporal_tv_max": (0.1, 0.9),
}
MAPPING_INT = frozenset({"despill_max_px"})
MAPPING_BOOL = ("accent_protect", "despeckle", "edge_snap_warp", "temporal_lock", "temporal_hysteresis")
SAMPLE_MODES = ("sprite", "mode_vote", "edge_snapped")
DESPILL_MODES = ("off", "auto", "green", "magenta")
MAPPING_ENUMS = {"sample_mode": SAMPLE_MODES, "despill": DESPILL_MODES}
COUNT_LIMITS = (4, 64)
RULE_RANGE = (0.0, 40.0)
MAX_RULES = 64
MAX_COLORS = 64

AUTO = {
    "schema": SCHEMA,
    "name": "auto",
    "palette": {
        "source": "auto",
        "count": 24,
        "colors": [],
        "exclude": [],
        "extract": {"accent_share": 0.02, "accent_dist": 12.0, "hue_dist": 6.0, "hue_deg": 20.0, "min_chroma": 0.07,
                    "accent_slots": 0.25, "fringe_px": 2, "fringe_ratio": 0.6},
    },
    "rules": [],
    "mapping": {
        "lightness_weight": 1.5, "accent_protect": True, "accent_cover": 0.34, "protect_share": 0.02,
        "outline_lightness": 0.36, "merge_threshold": 0.0, "despeckle": False, "accent_radius": 8.0,
        "sample_mode": "sprite", "edge_snap_warp": True, "despill": "off", "despill_max_px": 12,
        "temporal_lock": False, "temporal_motion_max": 3.5, "temporal_tv_max": 0.60, "temporal_hysteresis": True,
    },
}

BUILTIN_IDS = ("auto", "crisp-pixel", "edge-pixel", "clean-key")

_BUILTIN_OVERRIDES = {
    "auto": {},
    "crisp-pixel": {
        "name": "crisp-pixel",
        "mapping": {
            "sample_mode": "mode_vote", "accent_cover": 0.30, "despeckle": True,
            "temporal_lock": True, "temporal_motion_max": 3.5, "temporal_tv_max": 0.60, "temporal_hysteresis": True,
        },
    },
    "edge-pixel": {
        "name": "edge-pixel",
        "mapping": {
            "sample_mode": "edge_snapped", "edge_snap_warp": True, "lightness_weight": 1.6, "despeckle": False,
            "temporal_lock": True, "temporal_motion_max": 3.5, "temporal_tv_max": 0.60, "temporal_hysteresis": True,
        },
    },
    "clean-key": {
        "name": "clean-key",
        "mapping": {
            "sample_mode": "mode_vote", "despill": "auto", "despill_max_px": 12, "despeckle": True,
            "temporal_lock": True, "temporal_motion_max": 4.0, "temporal_tv_max": 0.65, "temporal_hysteresis": True,
        },
    },
}


# ---------------------------------------------------------------- colour maths

def oklab(rgb):
    """sRGB 0-255 (any shape ending in 3) to OKLab."""
    c = np.asarray(rgb, np.float64) / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                   [0.2119034982, 0.6806995451, 0.1073969566],
                   [0.0883024619, 0.2817188376, 0.6299787005]])
    lms = np.cbrt(c @ m1.T)
    m2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
                   [1.9779984951, -2.4285922050, 0.4505937099],
                   [0.0259040371, 0.7827717662, -0.8086757660]])
    return lms @ m2.T


def delta(a, b):
    """Plain OKLab distance x100 (about ΔE); what range sliders use."""
    return np.sqrt(((np.asarray(a) - np.asarray(b)) ** 2).sum(-1)) * 100


def keys(rgb):
    rgb = np.asarray(rgb, np.int64)
    return (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]


def unkey(k):
    k = np.asarray(k, np.int64)
    return np.stack([(k >> 16) & 255, (k >> 8) & 255, k & 255], -1)


def hexc(rgb):
    return "#%02x%02x%02x" % tuple(int(v) for v in rgb)


def parse_hex(value):
    if not isinstance(value, str) or len(value.lstrip("#")) != 6:
        raise ValueError("Colours must be six-digit hex values")
    value = value.lstrip("#")
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        raise ValueError("Colours must be six-digit hex values") from None


def nearest(lab, plab, weight=1.0):
    """Index of the nearest palette entry, lightness weighted, in chunks to bound memory."""
    w = np.array([weight, 1.0, 1.0])
    p = plab * w
    out = np.empty(len(lab), np.int64)
    for s in range(0, len(lab), 65536):
        x = lab[s:s + 65536] * w
        d = (x ** 2).sum(1)[:, None] - 2 * x @ p.T + (p ** 2).sum(1)[None]
        out[s:s + 65536] = np.argmin(d, 1)
    return out


# ---------------------------------------------------------------- profiles

def _number(value, limits, name, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (integer and not float(value).is_integer()):
        raise ValueError(f"Invalid post-processing value: {name}")
    lo, hi = limits
    if not lo <= value <= hi:
        raise ValueError(f"Post-processing value out of range: {name}")
    return int(value) if integer else float(value)


def normalize(profile):
    """Validate a profile (from the UI, a project or an imported file) and fill defaults."""
    if not isinstance(profile, dict) or profile.get("schema", SCHEMA) != SCHEMA:
        raise ValueError("Unsupported post-processing profile")
    if set(profile) - {"schema", "name", "palette", "rules", "mapping"}:
        raise ValueError("This is not a post-processing profile")
    out = copy.deepcopy(AUTO)
    name = profile.get("name", out["name"])
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 80 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError("Profile names need 1 to 80 characters on one line")
    out["name"] = name.strip()
    palette = profile.get("palette", {})
    if not isinstance(palette, dict):
        raise ValueError("Invalid post-processing palette")
    source = palette.get("source", "auto")
    if source not in ("auto", "fixed"):
        raise ValueError("Palette source must be auto or fixed")
    out["palette"]["source"] = source
    count = palette.get("count", out["palette"]["count"])
    out["palette"]["count"] = "auto" if count == "auto" else _number(count, COUNT_LIMITS, "count", integer=True)
    colors = palette.get("colors", [])
    if not isinstance(colors, list) or len(colors) > MAX_COLORS:
        raise ValueError("Invalid palette colours")
    seen, clean = set(), []
    for entry in colors:
        if not isinstance(entry, dict):
            raise ValueError("Invalid palette colours")
        rgb = hexc(parse_hex(entry.get("rgb")))
        if rgb not in seen:
            seen.add(rgb)
            row = {"rgb": rgb, "locked": bool(entry.get("locked", source == "fixed"))}
            # A fixed colour can hand its pixels to another palette colour ("merge into").
            if source == "fixed" and entry.get("merge"):
                row["merge"] = hexc(parse_hex(entry["merge"]))
            clean.append(row)
    if source == "fixed":
        targets = {c["rgb"]: c.get("merge") for c in clean}
        for row in clean:
            if row.get("merge") and (row["merge"] not in targets or targets[row["merge"]] or row["merge"] == row["rgb"]):
                raise ValueError("Merge palette colours into a colour that stays in the palette")
        if not any(not c.get("merge") for c in clean):
            raise ValueError("A fixed palette needs at least one colour")
    out["palette"]["colors"] = clean
    exclude = palette.get("exclude", [])
    if not isinstance(exclude, list) or len(exclude) > MAX_COLORS:
        raise ValueError("Invalid excluded accents")
    out["palette"]["exclude"] = _dedupe(hexc(parse_hex(c)) for c in exclude)
    extract = palette.get("extract", {})
    if not isinstance(extract, dict):
        raise ValueError("Invalid extraction settings")
    for key, limits in EXTRACT_LIMITS.items():
        if key in extract:
            out["palette"]["extract"][key] = _number(extract[key], limits, key, integer=key == "fringe_px")
    rules = profile.get("rules", [])
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise ValueError("Invalid colour rules")
    out["rules"], seen = [], set()
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict) or rule.get("action") not in ("merge", "keep"):
            raise ValueError("Colour rules must merge or keep")
        rule_id = base = str(rule.get("id") or f"r{i + 1}")[:32]
        n = i + 1
        while rule_id in seen:  # ids address rules in the editor; a hand-edited profile may repeat one
            rule_id, n = f"{base[:24]}-{n}", n + 1  # short enough to survive the next normalize unchanged
        seen.add(rule_id)
        clean_rule = {"id": rule_id, "from": hexc(parse_hex(rule.get("from"))),
                      "range": _number(rule.get("range", 6), RULE_RANGE, "range"), "action": rule["action"],
                      "enabled": bool(rule.get("enabled", True))}
        if rule["action"] == "merge":
            clean_rule["to"] = hexc(parse_hex(rule.get("to")))
        out["rules"].append(clean_rule)
    mapping = profile.get("mapping", {})
    if not isinstance(mapping, dict):
        raise ValueError("Invalid mapping settings")
    for key, limits in MAPPING_LIMITS.items():
        if key in mapping:
            out["mapping"][key] = _number(mapping[key], limits, key, integer=key in MAPPING_INT)
    for key in MAPPING_BOOL:
        if key in mapping:
            if type(mapping[key]) is not bool:
                raise ValueError(f"Invalid post-processing value: {key}")
            out["mapping"][key] = mapping[key]
    for key, choices in MAPPING_ENUMS.items():
        if key in mapping:
            if mapping[key] not in choices:
                raise ValueError(f"Invalid post-processing value: {key}")
            out["mapping"][key] = mapping[key]
    return out


def auto_profile():
    return copy.deepcopy(AUTO)


def builtin_profile(preset_id):
    if preset_id not in _BUILTIN_OVERRIDES:
        raise ValueError(f"Unknown built-in post-processing profile: {preset_id}")
    return normalize(_BUILTIN_OVERRIDES[preset_id])


def builtin_profiles():
    return {pid: builtin_profile(pid) for pid in BUILTIN_IDS}


PROFILE_BYTES = 256 * 1024
PROFILE_FORMAT = "h3-studio-postprocess"


def read_profile(path):
    """A profile file: Studio's exported JSON (wrapped with its format and schema) or a bare profile, such as an
    export's `postprocess-profile.json`."""
    with open(path, "rb") as f:
        raw = f.read(PROFILE_BYTES + 1)
    if len(raw) > PROFILE_BYTES:
        raise ValueError("Profile files are at most 256 KiB")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("This is not a post-processing profile") from error
    if isinstance(data, dict) and data.get("format") == PROFILE_FORMAT:
        data = data.get("profile")
    return normalize(data)


# ---------------------------------------------------------------- extraction

def opaque_pixels(frame):
    a = np.asarray(frame)
    return a[a[..., 3] >= 128][:, :3]


class Samples:
    """Colour statistics of the palette samples, binned to 5 bits a channel for speed."""

    def __init__(self, frames):
        self.frames = [np.asarray(f.convert("RGBA") if hasattr(f, "convert") else f) for f in frames]
        if not self.frames:
            raise ValueError("Choose at least one sample frame for the palette")
        bins = []
        for f in self.frames:
            m = f[..., 3] >= 128
            b = np.full(f.shape[:2], -1, np.int64)
            q = f[..., :3].astype(np.int64) >> 3
            b[m] = (q[m, 0] << 10) | (q[m, 1] << 5) | q[m, 2]
            bins.append(b)
        flat = np.concatenate([b[b >= 0] for b in bins])
        if not len(flat):
            raise ValueError("The palette samples have no visible pixels")
        rgb = np.concatenate([f[f[..., 3] >= 128][:, :3] for f in self.frames]).astype(np.float64)
        uniq, inv, counts = np.unique(flat, return_inverse=True, return_counts=True)
        sums = np.zeros((len(uniq), 3))
        np.add.at(sums, inv, rgb)
        self.colors = np.clip(np.round(sums / counts[:, None]), 0, 255).astype(np.int64)
        self.counts = counts.astype(np.float64)
        self.lab = oklab(self.colors)
        # Per-pixel bin index into self.colors, -1 for transparent.
        self.labels = []
        for b in bins:
            lab_img = np.full(b.shape, -1, np.int64)
            lab_img[b >= 0] = np.searchsorted(uniq, b[b >= 0])
            self.labels.append(lab_img)


def kmeans(lab, weights, k, fixed=(), iters=25):
    """Weighted k-means; `fixed` centres never move. Deterministic farthest-point seeding."""
    fixed = [np.asarray(f, np.float64) for f in fixed]
    centers = list(fixed) or [lab[np.argmax(weights)]]
    k = min(k, len(lab) + len(fixed))
    while len(centers) < k:
        d = np.min([((lab - c) ** 2).sum(1) for c in centers], axis=0)
        if not (d * weights).any():
            break
        centers.append(lab[np.argmax(d * weights)])
    centers = np.array(centers)
    nf = len(fixed)
    for _ in range(iters):
        idx = nearest(lab, centers)
        moved = False
        for j in range(nf, len(centers)):
            sel = idx == j
            if sel.any():
                c = np.average(lab[sel], axis=0, weights=weights[sel])
                moved |= not np.allclose(c, centers[j])
                centers[j] = c
        if not moved:
            break
    return centers, nearest(lab, centers)


def _erode(mask, steps):
    """Binary erosion with a 3x3 square, `steps` times (outside the frame counts as empty)."""
    for _ in range(steps):
        pad = np.pad(mask, 1, constant_values=False)
        h, w = mask.shape
        mask = np.logical_and.reduce([pad[y:y + h, x:x + w] for y in range(3) for x in range(3)])
    return mask


def _box_sum(mask, radius):
    """Count of set pixels in the (2r+1)^2 window around every pixel."""
    s = np.pad(np.asarray(mask, np.int64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    h, w = mask.shape
    y0 = np.clip(np.arange(h) - radius, 0, h)
    y1 = np.clip(np.arange(h) + radius + 1, 0, h)
    x0 = np.clip(np.arange(w) - radius, 0, w)
    x1 = np.clip(np.arange(w) + radius + 1, 0, w)
    return s[y1][:, x1] - s[y0][:, x1] - s[y1][:, x0] + s[y0][:, x0]


def area_resize(mask, size):
    """Area-weighted downscale of a 2-D mask to `size` (h, w), also for non-integer factors.
    The integral image is piecewise bilinear, so interpolating it gives exact fractional-cell sums."""
    hc, wc = mask.shape
    h, w = size
    s = np.pad(np.asarray(mask, np.float64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))

    def axis(n, length):
        pos = np.linspace(0, length, n + 1)
        lo = np.minimum(np.floor(pos).astype(np.int64), length - 1)
        return lo, pos - lo

    ly, fy = axis(h, hc)
    rows = s[ly] * (1 - fy)[:, None] + s[ly + 1] * fy[:, None]
    lx, fx = axis(w, wc)
    grid = rows[:, lx] * (1 - fx) + rows[:, lx + 1] * fx
    return (grid[1:, 1:] - grid[:-1, 1:] - grid[1:, :-1] + grid[:-1, :-1]) / ((hc / h) * (wc / w))


def _spans(pos, scale, n):
    # A source pixel [p, p+1) lands on output [p*scale, (p+1)*scale): at most two cells when downscaling.
    a, b = pos * scale, (pos + 1) * scale
    first = np.minimum(np.floor(a).astype(np.int64), n - 1)
    second = np.minimum(first + 1, n - 1)
    w1 = np.minimum(b, first + 1) - a
    w2 = np.where(b > first + 1, b - (first + 1), 0.0)
    return first, second, w1, w2


def cell_cover(labels, wanted, size):
    """Per sprite cell, the area share each wanted label covers in `labels` (an original-resolution index map that
    is downscaled to `size`), like an area resize of every label mask but touching only the wanted pixels.
    Returns (k, h, w) for k = len(wanted)."""
    hc, wc = labels.shape
    h, w = size
    lookup = np.full(int(max(labels.max(), max(wanted, default=0))) + 2, -1, np.int64)
    lookup[np.asarray(wanted, np.int64)] = np.arange(len(wanted))
    k = lookup[np.where(labels >= 0, labels, -1)]
    ys, xs = np.nonzero(k >= 0)
    out = np.zeros(len(wanted) * h * w)
    if not len(ys):
        return out.reshape(len(wanted), h, w)
    if hc < h or wc < w:  # never for sprites (crops are at least 256 px); keep the general path exact
        return np.stack([area_resize(labels == v, size) for v in wanted])
    k = k[ys, xs]
    fy, sy, wy1, wy2 = _spans(ys, h / hc, h)
    fx, sx, wx1, wx2 = _spans(xs, w / wc, w)
    base = k * h * w
    for cy, wy in ((fy, wy1), (sy, wy2)):
        for cx, wx in ((fx, wx1), (sx, wx2)):
            weight = wy * wx
            keep = weight > 0
            out += np.bincount((base + cy * w + cx)[keep], weights=weight[keep], minlength=out.size)
    return out.reshape(len(wanted), h, w)


def cell_votes(labels, n_classes, size):
    """Per sprite cell, the exact fractional-area coverage of every class `0..n_classes-1` in `labels`."""
    hc, wc = labels.shape
    h, w = size
    if n_classes <= 0:
        return np.zeros((0, h, w), np.float32)
    ys, xs = np.nonzero((labels >= 0) & (labels < n_classes))
    if not len(ys):
        return np.zeros((n_classes, h, w), np.float32)
    if hc < h or wc < w:
        return np.stack([area_resize(labels == c, size) for c in range(n_classes)]).astype(np.float32)
    out = np.zeros(n_classes * h * w, np.float64)
    k = labels[ys, xs].astype(np.int64)
    fy, sy, wy1, wy2 = _spans(ys, h / hc, h)
    fx, sx, wx1, wx2 = _spans(xs, w / wc, w)
    base = k * (h * w)
    for cy, wy in ((fy, wy1), (sy, wy2)):
        for cx, wx in ((fx, wx1), (sx, wx2)):
            weight = wy * wx
            keep = weight > 0
            out += np.bincount((base + cy * w + cx)[keep], weights=weight[keep], minlength=out.size)
    return out.astype(np.float32).reshape(n_classes, h, w)


# ---------------------------------------------------------------- pre-palette chroma despill

def _label8(mask):
    """Pure-NumPy 8-connected component labeling via horizontal run union-find. Returns (labels, count)."""
    mask = np.asarray(mask, dtype=bool)
    h, w = mask.shape
    labels = np.zeros((h, w), np.int32)
    if not mask.any():
        return labels, 0
    padded = np.pad(mask, ((0, 0), (1, 1)), constant_values=False)
    diff = padded[:, 1:].astype(np.int8) - padded[:, :-1].astype(np.int8)
    ry, rx0 = np.nonzero(diff == 1)
    _, rx1 = np.nonzero(diff == -1)
    n_runs = len(ry)
    parent = list(range(n_runs))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    # Group runs by row using searchsorted boundaries.
    row_breaks = np.flatnonzero(np.diff(ry)) + 1
    starts = np.concatenate(([0], row_breaks))
    ends = np.concatenate((row_breaks, [n_runs]))
    row_slices = {int(ry[s]): (int(s), int(e)) for s, e in zip(starts, ends)}
    ry_l, rx0_l, rx1_l = ry.tolist(), rx0.tolist(), rx1.tolist()

    for r, (s0, e0) in row_slices.items():
        nxt = row_slices.get(r + 1)
        if nxt is None:
            continue
        s1, e1 = nxt
        i, j = s0, s1
        while i < e0 and j < e1:
            a0, a1 = rx0_l[i], rx1_l[i]
            b0, b1 = rx0_l[j], rx1_l[j]
            if a0 <= b1 and b0 <= a1:
                union(i, j)
            if a1 < b1:
                i += 1
            elif b1 < a1:
                j += 1
            else:
                i += 1
                j += 1

    remap = {}
    next_id = 0
    for i in range(n_runs):
        root = find(i)
        cid = remap.get(root)
        if cid is None:
            next_id += 1
            cid = remap[root] = next_id
        labels[ry_l[i], rx0_l[i]:rx1_l[i]] = cid
    return labels, next_id


def _silhouette_boundary4(solid):
    pad = np.pad(solid, 1, constant_values=False)
    return solid & ~(pad[:-2, 1:-1] & pad[2:, 1:-1] & pad[1:-1, :-2] & pad[1:-1, 2:])


def _chroma_mask(rgb, solid, family):
    r = rgb[..., 0].astype(np.int32)
    g = rgb[..., 1].astype(np.int32)
    b = rgb[..., 2].astype(np.int32)
    if family == "green":
        max_rb = np.maximum(r, b)
        cyan = (b > r + 20) & (b >= 0.72 * g)
        dom = np.minimum(0.14 * np.maximum(g, 1), 22.0)
        return solid & (g >= 70) & ((g - max_rb) >= 18) & ((g - max_rb) >= dom) & ~cyan
    if family == "magenta":
        min_rb = np.minimum(r, b)
        max_rb = np.maximum(r, b)
        dom = np.minimum(0.14 * np.maximum(max_rb, 1), 22.0)
        return (
            solid
            & (min_rb >= 70)
            & (min_rb >= 0.60 * max_rb)
            & ((min_rb - g) >= 18)
            & ((min_rb - g) >= dom)
        )
    raise ValueError(f"Unknown despill family: {family}")


def _small_boundary_artifact(rgb, solid, boundary, family, max_px):
    mask = _chroma_mask(rgb, solid, family)
    if not mask.any():
        return np.zeros(solid.shape, bool), mask
    labels, count = _label8(mask)
    if not count:
        return np.zeros(solid.shape, bool), mask
    sizes = np.bincount(labels.ravel(), minlength=count + 1)
    touches = np.zeros(count + 1, bool)
    touches[labels[boundary]] = True
    touches[0] = False
    kill = touches & (sizes > 0) & (sizes < max_px)
    return kill[labels], mask


def _nearest_donor(artifact, donors):
    """For every True pixel in `artifact`, return (donor_y, donor_x) of the nearest True pixel in `donors`."""
    h, w = artifact.shape
    dy = np.full((h, w), -1, np.int32)
    dx = np.full((h, w), -1, np.int32)
    ay_all, ax_all = np.nonzero(artifact)
    if not len(ay_all) or not donors.any():
        return dy, dx
    # Slice to the tight bounding box of `artifact | seeds` (artifact bbox padded by 1px) for fast BFS.
    y0 = max(0, int(ay_all.min()) - 1)
    y1 = min(h, int(ay_all.max()) + 2)
    x0 = max(0, int(ax_all.min()) - 1)
    x1 = min(w, int(ax_all.max()) + 2)
    bh, bw = y1 - y0, x1 - x0
    art_sub = artifact[y0:y1, x0:x1]
    don_sub = donors[y0:y1, x0:x1]
    pad_art = np.pad(art_sub, 1, constant_values=False)
    adj_art = np.logical_or.reduce([pad_art[y:y + bh, x:x + bw] for y in range(3) for x in range(3)])
    seeds_sub = don_sub & adj_art
    sy, sx = np.nonzero(seeds_sub)
    if len(sy):
        # Multi-source BFS over plain Python lists on the tight bounding box.
        art_l = art_sub.tolist()
        dy_l = [[-1] * bw for _ in range(bh)]
        dx_l = [[-1] * bw for _ in range(bh)]
        q = deque()
        for y, x in zip(sy.tolist(), sx.tolist()):
            dy_l[y][x] = y + y0
            dx_l[y][x] = x + x0
            q.append((y, x))
        nbrs = ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1))
        while q:
            cy, cx = q.popleft()
            oy, ox = dy_l[cy][cx], dx_l[cy][cx]
            for ny_d, nx_d in nbrs:
                ny, nx = cy + ny_d, cx + nx_d
                if 0 <= ny < bh and 0 <= nx < bw and art_l[ny][nx] and dy_l[ny][nx] < 0:
                    dy_l[ny][nx] = oy
                    dx_l[ny][nx] = ox
                    q.append((ny, nx))
        dy[y0:y1, x0:x1] = np.asarray(dy_l, np.int32)
        dx[y0:y1, x0:x1] = np.asarray(dx_l, np.int32)
    # Detached floating artifact islands not touching any donor: exact nearest donor on the donor boundary.
    unreached = artifact & (dy < 0)
    if unreached.any():
        donor_edge = _silhouette_boundary4(donors)
        ey, ex = np.nonzero(donor_edge)
        uy, ux = np.nonzero(unreached)
        ey_i = ey.astype(np.int64)
        ex_i = ex.astype(np.int64)
        for s in range(0, len(uy), 256):
            cy = uy[s:s + 256].astype(np.int64)[:, None]
            cx = ux[s:s + 256].astype(np.int64)[:, None]
            d2 = (cy - ey_i[None]) ** 2 + (cx - ex_i[None]) ** 2
            best = np.argmin(d2, axis=1)
            dy[uy[s:s + 256], ux[s:s + 256]] = ey[best]
            dx[uy[s:s + 256], ux[s:s + 256]] = ex[best]
    return dy, dx


def detect_despill_family(frames, max_px=12):
    """Choose a sequence-consistent chroma family ('green', 'magenta', or 'off') from small boundary spill."""
    g_total, m_total = 0, 0
    for frame in frames:
        a = np.asarray(frame)
        solid = a[..., 3] > 0
        if not solid.any():
            continue
        boundary = _silhouette_boundary4(solid)
        g_art, _ = _small_boundary_artifact(a[..., :3], solid, boundary, "green", max_px)
        m_art, _ = _small_boundary_artifact(a[..., :3], solid, boundary, "magenta", max_px)
        g_total += int(g_art.sum())
        m_total += int(m_art.sum())
    if g_total > m_total and g_total > 0:
        return "green"
    if m_total > 0:
        return "magenta"
    return "off"


def despill_rgba(rgba, family="auto", max_px=12):
    """Recolour small 8-connected boundary chroma-key spill components from the nearest non-spill opaque pixel.
    Interior components and large boundary props (>= `max_px`) are untouched; alpha is never modified."""
    a = np.asarray(rgba)
    if family == "off":
        return a.copy()
    if family not in ("auto", "green", "magenta"):
        raise ValueError(f"Invalid despill mode: {family}")
    solid = a[..., 3] > 0
    if not solid.any():
        return a.copy()
    boundary = _silhouette_boundary4(solid)
    if family == "auto":
        g_art, g_mask = _small_boundary_artifact(a[..., :3], solid, boundary, "green", max_px)
        m_art, m_mask = _small_boundary_artifact(a[..., :3], solid, boundary, "magenta", max_px)
        g_n, m_n = int(g_art.sum()), int(m_art.sum())
        if g_n > m_n and g_n > 0:
            artifact, mask = g_art, g_mask
        elif m_n > 0:
            artifact, mask = m_art, m_mask
        else:
            return a.copy()
    else:
        artifact, mask = _small_boundary_artifact(a[..., :3], solid, boundary, family, max_px)
    if not artifact.any():
        return a.copy()
    donors = solid & ~mask
    if not donors.any():
        donors = solid & ~artifact
    if not donors.any():
        return a.copy()
    dy, dx = _nearest_donor(artifact, donors)
    out = a.copy()
    ay, ax = np.nonzero(artifact)
    valid = dy[ay, ax] >= 0
    if valid.any():
        ay, ax = ay[valid], ax[valid]
        out[ay, ax, :3] = a[dy[ay, ax], dx[ay, ax], :3]
    return out


# ---------------------------------------------------------------- edge-snapped cut fitting & robust sampling

def _fit_axis_cuts(profile, length, target_n, allow_warp=True):
    """1D DP cut fitting along one axis of `length` into `target_n` cells, returning (cuts, support)."""
    if target_n <= 0:
        raise ValueError("Target grid size must be positive")
    if length <= target_n:
        cuts = np.round(np.linspace(0, length, target_n + 1)).astype(np.int64)
        return cuts, 0.0
    step = length / float(target_n)
    interior = profile[1:length]
    scale_ref = float(np.percentile(interior, 95)) if len(interior) else 0.0
    if scale_ref <= 1e-8:
        cuts = np.round(np.linspace(0, length, target_n + 1)).astype(np.int64)
        return cuts, 0.0
    edge_norm = np.clip(profile / scale_ref, 0.0, 2.5)

    if not allow_warp:
        base = np.linspace(0.0, float(length), target_n + 1)
        half = max(1, int(round(step * 0.5)))
        best_cuts, best_score = None, -1.0
        for shift in np.linspace(-half, half, 2 * half + 1):
            c = np.round(base + shift).astype(np.int64)
            c[0], c[-1] = 0, length
            c = np.clip(c, 0, length)
            if np.any(np.diff(c) <= 0):
                continue
            score = float(edge_norm[c[1:-1]].mean())
            if score > best_score:
                best_score, best_cuts = score, c
        if best_cuts is None:
            best_cuts = np.round(base).astype(np.int64)
            best_score = float(edge_norm[best_cuts[1:-1]].mean())
        return best_cuts, best_score

    win = max(1, int(round(min(step * 0.7, max(2.0, length * 0.025)))))
    d_min = max(1, int(np.floor(step * 0.55)))
    d_max = max(d_min + 1, int(np.ceil(step * 1.45)))
    alpha_step = 0.6
    alpha_drift = 0.08

    cands = [np.array([0], np.int64)]
    dps = [np.array([0.0], np.float64)]
    ptrs = [np.zeros(1, np.int64)]
    for i in range(1, target_n):
        ideal = i * step
        lo = max(i, int(np.floor(ideal)) - win)
        hi = min(length - (target_n - i), int(np.ceil(ideal)) + win)
        if lo > hi:
            lo = hi = max(i, min(length - (target_n - i), int(round(ideal))))
        cur = np.arange(lo, hi + 1, dtype=np.int64)
        prev = cands[-1]
        d = cur[:, None] - prev[None, :]
        valid = (d >= d_min) & (d <= d_max)
        # Guarantee at least one valid transition from `prev` (step >= 1) only for stranded rows.
        stranded = ~valid.any(axis=1)
        if stranded.any():
            valid |= stranded[:, None] & (d >= 1)
        trans = np.where(valid, dps[-1][None, :] - alpha_step * ((d - step) / step) ** 2, -1e12)
        best_p = np.argmax(trans, axis=1)
        score = trans[np.arange(len(cur)), best_p] + edge_norm[cur] - alpha_drift * ((cur - ideal) / step) ** 2
        cands.append(cur)
        dps.append(score)
        ptrs.append(best_p)

    prev = cands[-1]
    d_last = length - prev
    valid_last = (d_last >= d_min) & (d_last <= d_max)
    if not valid_last.any():
        valid_last = d_last >= 1
    final_scores = np.where(valid_last, dps[-1] - alpha_step * ((d_last - step) / step) ** 2, -1e12)
    idx = int(np.argmax(final_scores))
    cuts = np.empty(target_n + 1, np.int64)
    cuts[target_n] = length
    for i in range(target_n - 1, -1, -1):
        cuts[i] = cands[i][idx]
        idx = int(ptrs[i][idx])
    support = float(edge_norm[cuts[1:-1]].mean()) if target_n > 1 else 0.0
    return cuts, support


def _fit_edge_cuts_with_score(rgba, target_w, target_h, allow_warp=True):
    a = np.asarray(rgba)
    h, w = a.shape[:2]
    alpha = a[..., 3].astype(np.float32) / 255.0
    premul = np.empty((h, w, 4), np.float32)
    premul[..., :3] = (a[..., :3].astype(np.float32) / 255.0) * alpha[..., None]
    premul[..., 3] = alpha
    gx = np.zeros(w + 1, np.float64)
    if w > 1:
        gx[1:w] = np.abs(premul[:, 1:, :] - premul[:, :-1, :]).sum(axis=-1).mean(axis=0)
    gy = np.zeros(h + 1, np.float64)
    if h > 1:
        gy[1:h] = np.abs(premul[1:, :, :] - premul[:-1, :, :]).sum(axis=-1).mean(axis=1)
    x_lines, sx = _fit_axis_cuts(gx, w, target_w, allow_warp=allow_warp)
    y_lines, sy = _fit_axis_cuts(gy, h, target_h, allow_warp=allow_warp)
    return x_lines, y_lines, 0.5 * (sx + sy)


def fit_edge_cuts(rgba, target_w, target_h, allow_warp=True):
    """Fit edge-snapped pixel grid cuts `(x_lines, y_lines)` onto premultiplied RGBA gradient profiles."""
    x_lines, y_lines, _ = _fit_edge_cuts_with_score(rgba, target_w, target_h, allow_warp=allow_warp)
    return x_lines, y_lines


def compute_shared_cuts(sources, crop, size, allow_warp=True):
    """Fit ONE shared `(x_lines, y_lines)` grid across up to 6 evenly-spaced sources (highest edge-fit support)."""
    h, w = (size, size) if isinstance(size, int) else size
    valid = [s for s in sources if s is not None]
    if not valid:
        return None
    if len(valid) <= 6:
        chosen = valid
    else:
        idxs = np.linspace(0, len(valid) - 1, 6).round().astype(int)
        chosen = [valid[i] for i in dict.fromkeys(idxs.tolist())]
    best_cuts, best_score = None, -1.0
    for src in chosen:
        a = np.asarray(src)
        if crop is not None:
            x0, y0, x1, y1 = crop
            a = a[y0:y1, x0:x1]
        hard = a.copy()
        hard[..., 3] = np.where(a[..., 3] >= 128, 255, 0)
        x_lines, y_lines, score = _fit_edge_cuts_with_score(hard, w, h, allow_warp=allow_warp)
        if best_cuts is None or score > best_score:
            best_cuts, best_score = (x_lines, y_lines), score
    return best_cuts


def sample_robust_cells(rgba, x_lines, y_lines):
    """Center-priority robust cell recovery on `(x_lines, y_lines)`:
    3x3 coherence check around cell center (if >=3 opaque neighbors match within 0.10 RGB, keep exact center),
    else 5x5 median of opaque samples."""
    a = np.asarray(rgba)
    H, W = a.shape[:2]
    h, w = len(y_lines) - 1, len(x_lines) - 1
    cy = np.clip(((np.asarray(y_lines[:-1], np.int64) + np.asarray(y_lines[1:], np.int64)) // 2), 0, H - 1)
    cx = np.clip(((np.asarray(x_lines[:-1], np.int64) + np.asarray(x_lines[1:], np.int64)) // 2), 0, W - 1)
    rgb_f = a[..., :3].astype(np.float32) / 255.0
    opaque = a[..., 3] >= 128

    gy = cy[:, None]
    gx = cx[None, :]
    center_rgb = rgb_f[gy, gx]
    center_op = opaque[gy, gx]
    matches = np.zeros((h, w), np.int32)
    for dy_o in (-1, 0, 1):
        ny = gy + dy_o
        vy = (ny >= 0) & (ny < H)
        ny_c = np.clip(ny, 0, H - 1)
        for dx_o in (-1, 0, 1):
            if dy_o == 0 and dx_o == 0:
                continue
            nx = gx + dx_o
            valid = vy & (nx >= 0) & (nx < W)
            nx_c = np.clip(nx, 0, W - 1)
            dist = np.sqrt(((rgb_f[ny_c, nx_c] - center_rgb) ** 2).sum(axis=-1))
            matches += (valid & opaque[ny_c, nx_c] & (dist <= 0.10)).astype(np.int32)

    coherent = center_op & (matches >= 3)
    out = np.zeros((h, w, 4), np.uint8)
    out[coherent, :3] = a[cy[:, None], cx[None, :], :3][coherent]
    out[coherent, 3] = 255

    fy, fx = np.nonzero(~coherent)
    if len(fy):
        py = cy[fy][:, None]
        px = cx[fx][:, None]
        offs = [(dy_o, dx_o) for dy_o in range(-2, 3) for dx_o in range(-2, 3)]
        oy = np.array([o[0] for o in offs], np.int64)[None, :]
        ox = np.array([o[1] for o in offs], np.int64)[None, :]
        ny = py + oy
        nx = px + ox
        valid = (ny >= 0) & (ny < H) & (nx >= 0) & (nx < W)
        ny_c = np.clip(ny, 0, H - 1)
        nx_c = np.clip(nx, 0, W - 1)
        op5 = valid & opaque[ny_c, nx_c]
        cnt = op5.sum(axis=1)
        has = cnt > 0
        if has.any():
            vals = a[ny_c[has], nx_c[has], :3].astype(np.int16)
            vals[~op5[has]] = 256
            vals.sort(axis=1)
            c_has = cnt[has]
            rows = np.arange(len(c_has))
            lo = (c_has - 1) // 2
            hi = c_has // 2
            med = ((vals[rows, lo] + vals[rows, hi] + 1) // 2).astype(np.uint8)
            out[fy[has], fx[has], :3] = med
            out[fy[has], fx[has], 3] = 255
    return out


def _hue(lab):
    return np.degrees(np.arctan2(lab[..., 2], lab[..., 1]))


def _chroma(lab):
    return np.hypot(lab[..., 1], lab[..., 2])


def find_accents(samples, extract, outline_lightness):
    """Small colour groups that the main colours cannot represent, that form real patches and are not matte fringe."""
    lab, counts = samples.lab, samples.counts
    total = counts.sum()
    major, _ = kmeans(lab, counts, 12)
    # Fine enough that a mouth (a few hundred pixels) is not averaged into the skin shadow next to it.
    centers, idx = kmeans(lab, np.sqrt(counts), 128)
    top = float(major[:, 0].max())
    share = np.bincount(idx, weights=counts, minlength=len(centers)) / total
    cands = []
    for j in np.where((share > 0) & (share < extract["accent_share"]))[0]:
        d = delta(major, centers[j])
        near = major[np.argmin(d)]
        dist = float(d.min())
        chroma = float(_chroma(centers[j]))
        dh = abs((_hue(centers[j]) - _hue(near) + 180) % 360 - 180)
        by_hue = dist > extract["hue_dist"] and chroma >= extract["min_chroma"] and dh > extract["hue_deg"]
        # Same hue but much more saturated than its main colour, e.g. a red mouth next to a muted skin shadow.
        by_vivid = dist > extract["hue_dist"] and chroma >= extract["min_chroma"] and chroma - float(_chroma(near)) >= 0.05
        # Highlights (eye glints, shine) are brighter than every main colour but carry no hue.
        by_light = dist > extract["hue_dist"] and centers[j, 0] > top + 0.03
        if dist > extract["accent_dist"]:
            kind = "dist"
        elif by_hue:
            kind = "hue"
        elif by_vivid:
            kind = "vivid"
        elif by_light:
            kind = "light"
        else:
            continue
        cands.append(dict(j=int(j), dist=dist, chroma=max(chroma, extract["min_chroma"]) if kind == "light" else chroma,
                          kind=kind))
    # Shades of one accent share one slot.
    groups = []
    for c in sorted(cands, key=lambda c: -c["dist"]):
        home = next((g for g in groups if delta(centers[g["lead"]], centers[c["j"]]) < 8), None)
        if home:
            home["clusters"].append(c["j"])
        else:
            groups.append(dict(lead=c["j"], clusters=[c["j"]], dist=c["dist"], chroma=c["chroma"], kind=c["kind"]))
    pixel_groups = [idx[np.clip(l, 0, None)] for l in samples.labels]
    scale = samples.frames[0].shape[0] / 256
    min_patch = max(2, int(round(2 * scale * scale)))
    # A real patch has `min_patch` pixels close together, not scattered single pixels.
    window = max(1, int(np.ceil(np.sqrt(min_patch))) // 2 + 1)
    ring_px = max(1, int(round(extract["fringe_px"] * scale)))
    rings = []
    for f in samples.frames:
        solid = f[..., 3] >= 128
        rings.append(solid & ~_erode(solid, ring_px))
    accents = []
    for g in groups:
        gshare = float(share[g["clusters"]].sum())
        if gshare >= extract["accent_share"] or centers[g["lead"], 0] < outline_lightness:
            continue
        patch, members, on_ring, where = 0, 0, 0, None
        for fi, (labels, groups_img, ring) in enumerate(zip(samples.labels, pixel_groups, rings)):
            mask = (labels >= 0) & np.isin(groups_img, g["clusters"])
            members += int(mask.sum())
            on_ring += int((mask & ring).sum())
            if mask.any():
                dense = np.where(mask, _box_sum(mask, window), 0)
                best = int(np.argmax(dense))
                if dense.flat[best] > patch:
                    patch = int(dense.flat[best])
                    y, x = divmod(best, mask.shape[1])
                    where = {"set": "samples", "frame": fi, "x": int(x), "y": int(y)}
        if patch < min_patch or (members and on_ring / members >= extract["fringe_ratio"]):
            continue
        j = g["lead"]
        sel = np.where(idx == j)[0]
        rep = samples.colors[sel[np.argmin(((lab[sel] - centers[j]) ** 2).sum(1))]]
        accents.append(dict(rgb=hexc(rep), share=gshare, dist=g["dist"], kind=g["kind"], patch=patch, where=where,
                            score=g["dist"] * np.sqrt(gshare) * max(g["chroma"], 0.02),
                            members=np.where(np.isin(idx, g["clusters"]))[0]))
    accents.sort(key=lambda a: -a["score"])
    used = np.where(share >= 0.005)[0] if (share >= 0.005).any() else np.arange(len(share))
    o = used[np.argmin(centers[used, 0])]
    sel = np.where(idx == o)[0]
    outline = hexc(samples.colors[sel[np.argmin(((lab[sel] - centers[o]) ** 2).sum(1))]])
    return accents, outline


def _dedupe(rgbs):
    out = []
    for c in rgbs:
        if c not in out:
            out.append(c)
    return out


def _build(samples, count, locked, accents, outline):
    # Locked colours always stay, even past the colour count; accents only fill what is left.
    fixed = _dedupe([*locked, outline, *[a["rgb"] for a in accents]])[:max(count, len(_dedupe(locked)))]
    count = max(count, len(fixed))
    flab = oklab(np.array([parse_hex(c) for c in fixed]))
    centers, idx = kmeans(samples.lab, samples.counts, count, fixed=flab)
    free = []
    for j in range(len(fixed), len(centers)):
        sel = np.where(idx == j)[0]
        if len(sel):
            free.append(hexc(samples.colors[sel[np.argmin(((samples.lab[sel] - centers[j]) ** 2).sum(1))]]))
    return _dedupe(fixed + free)


def assign(lab, plab, accent, weight, radius):
    """Nearest palette entry (lightness weighted), but an accent entry only takes colours within `radius` ΔE of
    it (or up to max(radius, 22) ΔE for vivid same-hue shades): a small red accent must not pull a grey-brown nose,
    while darker shades of a vivid multi-shade accent stay with their accent instead of falling back to brown/grey."""
    idx = nearest(lab, plab, weight)
    if accent.any() and not accent.all():
        dist = delta(lab, plab[idx])
        dh = np.abs((_hue(lab) - _hue(plab[idx]) + 180.0) % 360.0 - 180.0)
        same_vivid = (_chroma(lab) >= 0.08) & (_chroma(plab[idx]) >= 0.08) & (dh <= 25.0)
        reach = np.where(same_vivid, max(float(radius), 22.0), float(radius))
        far = accent[idx] & (dist > reach)
        if far.any():
            base = np.flatnonzero(~accent)
            idx[far] = base[nearest(lab[far], plab[base], weight)]
    return idx


def _merge_close(palette, shares, locked, threshold):
    """Fold palette colours closer than `threshold` into their more used neighbour; locked colours stay."""
    out = list(palette)
    while threshold > 0 and len(out) > 1:
        lab = oklab(np.array([parse_hex(c) for c in out]))
        pairs = sorted((float(delta(lab[i], lab[j])), i, j) for i in range(len(out)) for j in range(i + 1, len(out)))
        drop = None
        for d, i, j in pairs:
            if d >= threshold:
                break
            weaker = sorted((i, j), key=lambda n: (out[n] in locked, shares.get(out[n], 0)))[0]
            if out[weaker] not in locked:
                drop = weaker
                break
        if drop is None:
            break
        out.pop(drop)
    return out


def palette_errors(samples, palette, accents, weight, radius):
    plab = oklab(np.array([parse_hex(c) for c in palette]))
    kept = {a["rgb"] for a in accents}
    idx = assign(samples.lab, plab, np.array([c in kept for c in palette]), weight, radius)
    err = delta(samples.lab, plab[idx])
    mean = float(np.average(err, weights=samples.counts))
    worst = 0.0
    for a in accents:
        if len(a["members"]):
            worst = max(worst, float(np.average(err[a["members"]], weights=samples.counts[a["members"]])))
    return mean, worst


def _sprite_accents(samples, extract, outline_lightness, sprites, known):
    """Accents seen only in rendered sprites: a 1-2 px mouth line in the master becomes a visible stroke there."""
    found, _ = find_accents(Samples(sprites), extract, outline_lightness)
    out = []
    for a in found:
        if a["where"]:
            a["where"] = {**a["where"], "set": "sprites"}
        lab = oklab(np.array([parse_hex(a["rgb"])]))[0]
        if any(delta(lab, oklab(np.array([parse_hex(k["rgb"])]))[0]) < 5 for k in known + out):
            continue
        # Members are counted on the full-size samples so the error check stays comparable.
        a["members"] = np.where(delta(samples.lab, lab) < 8)[0]
        out.append(a)
    return out


def extract(samples, profile, sprites=None):
    """Resolve the profile's palette on the given samples. Returns the palette state stored in the project.
    `sprites` are rendered frames; accents that only show at sprite size are looked for there too."""
    profile = normalize(profile)
    pal, mapping = profile["palette"], profile["mapping"]
    weight = mapping["lightness_weight"]
    if not isinstance(samples, Samples):
        samples = Samples(samples)
    accents, outline = find_accents(samples, pal["extract"], mapping["outline_lightness"])
    if sprites:
        accents = sorted(accents + _sprite_accents(samples, pal["extract"], mapping["outline_lightness"], sprites,
                                                   accents), key=lambda a: -a["score"])
    excluded = set(pal["exclude"])
    accents = [a for a in accents if a["rgb"] not in excluded]
    locked = [c["rgb"] for c in pal["colors"] if c["locked"]]
    merged = {}
    if pal["source"] == "fixed":
        colors = [c["rgb"] for c in pal["colors"]]
        merged = {c["rgb"]: c["merge"] for c in pal["colors"] if c.get("merge")}
        kept = []
    else:
        counts = [pal["count"]] if pal["count"] != "auto" else list(range(16, 33, 4))
        for count in counts:
            slots = max(1, int(round(count * pal["extract"]["accent_slots"]))) if pal["extract"]["accent_slots"] else 0
            kept = accents[:slots]
            colors = _build(samples, count, locked, kept, outline)
            if pal["count"] == "auto":
                mean, worst = palette_errors(samples, colors, kept, weight, mapping["accent_radius"])
                if mean < 3.5 and worst < 6:
                    break
    kept_rgb = {a["rgb"] for a in kept}
    radius = mapping["accent_radius"]
    plab = oklab(np.array([parse_hex(c) for c in colors]))
    idx = assign(samples.lab, plab, np.array([c in kept_rgb for c in colors]), weight, radius)
    share = np.bincount(idx, weights=samples.counts, minlength=len(colors)) / samples.counts.sum()
    shares = {c: float(s) for c, s in zip(colors, share)}
    if pal["source"] == "auto":  # a fixed palette is exactly what the user chose
        colors = _merge_close(colors, shares, set(locked), mapping["merge_threshold"])
    plab = oklab(np.array([parse_hex(c) for c in colors]))
    idx = assign(samples.lab, plab, np.array([c in kept_rgb for c in colors]), weight, radius)
    target = np.array([colors.index(merged.get(c, c)) for c in colors])
    share = np.bincount(target[idx], weights=samples.counts, minlength=len(colors)) / samples.counts.sum()
    order = np.argsort(plab[:, 0])
    entries = []
    for i in order:
        row = {"rgb": colors[i], "share": round(float(share[i]), 5), "locked": colors[i] in locked,
               "accent": colors[i] in kept_rgb}
        if colors[i] in merged:
            row["merge"] = merged[colors[i]]
        entries.append(row)
    suggestions = [{"rgb": a["rgb"], "share": round(a["share"], 5), "kind": a["kind"], "where": a["where"],
                    "kept": a["rgb"] in kept_rgb} for a in accents]
    state = {"colors": entries, "outline": outline, "accents": suggestions}
    state["sha256"] = digest_state(profile, state)
    return state


def digest_state(profile, palette_state):
    body = {"version": VERSION, "rules": profile["rules"], "mapping": profile["mapping"],
            "colors": [[c["rgb"], c.get("merge"), bool(c.get("accent"))] for c in palette_state["colors"]],
            "small": [c["rgb"] for c in palette_state["colors"] if c["share"] < profile["mapping"]["protect_share"]]}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------- mapping

class Mapper:
    """Rules and palette resolved once; maps any frame with a per-colour lookup."""

    def __init__(self, profile, palette_state):
        self.profile = normalize(profile)
        self.mapping = self.profile["mapping"]
        self.palette = [c["rgb"] for c in palette_state["colors"]]
        if not self.palette:
            raise ValueError("The post-processing palette is empty")
        share = self.mapping["protect_share"]
        merged = {c["rgb"]: c["merge"] for c in palette_state["colors"] if c.get("merge")}
        # Colours that cover little of the character can be restored where blending hid them.
        self.small = {c["rgb"] for c in palette_state["colors"]
                      if (c["share"] < share or c.get("accent")) and c["rgb"] not in merged}
        self.rules = [r for r in self.profile["rules"] if r["enabled"]]
        # Kept and merge-target colours join the output palette; a rule that outputs a merged palette colour outputs
        # its target instead, so merging a colour removes it everywhere and unmerging brings the rules back as they were.
        rule_out = [merged.get(c, c) for c in (r["from"] if r["action"] == "keep" else r["to"] for r in self.rules)]
        extra = rule_out
        self.output = _dedupe(self.palette + extra)
        self.rgb = np.array([parse_hex(c) for c in self.output], np.uint8)
        self.lab = oklab(self.rgb)
        self.base_lab = self.lab[: len(self.palette)]
        self.accent = np.array([bool(c.get("accent")) for c in palette_state["colors"]])
        # Merged palette colours still catch their pixels but hand them to their target.
        self.alias = np.array([self.output.index(merged.get(c, c)) for c in self.palette], np.int64)
        self.used = _dedupe([self.output[i] for i in self.alias] + extra)
        self.dark = self.lab[:, 0] < self.mapping["outline_lightness"]
        self.small_idx = np.array([i for i, c in enumerate(self.output) if c in self.small and not self.dark[i]], np.int64)
        self.rule_lab = oklab(np.array([parse_hex(r["from"]) for r in self.rules])) if self.rules else np.zeros((0, 3))
        self.rule_to = np.array([self.output.index(c) for c in rule_out], np.int64)
        self.digest = hashlib.sha256(json.dumps({"v": VERSION, "out": self.output, "merged": merged, "rules": self.rules,
                                                 "mapping": self.mapping, "small": sorted(self.small),
                                                 "accent": [c for c, a in zip(self.palette, self.accent) if a]},
                                                sort_keys=True).encode()).hexdigest()

    def index(self, rgb):
        """Output palette index for each colour (N,3)."""
        lab = oklab(rgb)
        idx = self.alias[assign(lab, self.base_lab, self.accent, self.mapping["lightness_weight"], self.mapping["accent_radius"])]
        if len(self.rules):
            claimed = np.zeros(len(lab), bool)
            for r in range(len(self.rules)):
                hit = ~claimed & (delta(lab, self.rule_lab[r]) <= self.rules[r]["range"])
                idx[hit] = self.rule_to[r]
                claimed |= hit
        return idx

    def frame_index(self, frame):
        """Palette index per pixel; -1 where transparent."""
        a = np.asarray(frame)
        solid = a[..., 3] > 0
        out = np.full(a.shape[:2], -1, np.int64)
        if solid.any():
            k = keys(a[..., :3][solid])
            uniq, inv = np.unique(k, return_inverse=True)
            out[solid] = self.index(unkey(uniq))[inv]
        return out

    def _prepare_source(self, source, crop, sprite_size=None, despill_family=None):
        x0, y0, x1, y1 = crop
        region = np.asarray(source)[y0:y1, x0:x1]
        hard = region.copy()
        hard[..., 3] = np.where(region[..., 3] >= 128, 255, 0)
        family = self.mapping["despill"] if despill_family is None else despill_family
        if family != "off":
            if isinstance(sprite_size, tuple):
                sh, sw = max(1, int(sprite_size[0])), max(1, int(sprite_size[1]))
            elif sprite_size:
                sh = sw = max(1, int(sprite_size))
            else:
                sh = sw = 128
            area_ratio = ((x1 - x0) * (y1 - y0)) / max(1, sw * sh)
            max_px = max(1, int(round(self.mapping["despill_max_px"] * area_ratio)))
            hard = despill_rgba(hard, family=family, max_px=max_px)
        return hard

    def source_index(self, source, crop, *, sprite_size=None, despill_family=None):
        """Palette index map of the cropped original frame (alpha hardened), reusable for every sprite size."""
        hard = self._prepare_source(source, crop, sprite_size=sprite_size, despill_family=despill_family)
        return self.frame_index(hard).astype(np.int16)

    def protects(self):
        return bool(self.mapping["accent_protect"] and len(self.small_idx))

    def _apply_one(self, frame, source=None, crop=None, sidx=None, cuts=None, despill_family=None,
                   apply_despeckle=True, want_raw=False):
        a = np.asarray(frame).copy()
        h, w = a.shape[:2]
        solid = a[..., 3] > 0
        mode = self.mapping["sample_mode"]
        family = self.mapping["despill"] if despill_family is None else despill_family
        hard = None
        if source is not None and crop is not None:
            need_hard = mode == "edge_snapped" or want_raw or (sidx is None and (mode == "mode_vote" or self.protects()))
            if need_hard:
                hard = self._prepare_source(source, crop, sprite_size=(h, w), despill_family=family)
                if sidx is None and (mode == "mode_vote" or self.protects()):
                    sidx = self.frame_index(hard).astype(np.int16)
        votes = cell_votes(sidx, len(self.output), (h, w)) if (sidx is not None and mode == "mode_vote") else None

        src_sprite = None
        if mode == "mode_vote" and votes is not None:
            vsum = votes.sum(0)
            idx = np.full((h, w), -1, np.int64)
            has_vote = solid & (vsum > 0)
            idx[has_vote] = np.argmax(votes, axis=0)[has_vote]
            miss = solid & ~has_vote
            if miss.any():
                src_sprite = despill_rgba(a, family=family, max_px=self.mapping["despill_max_px"]) if family != "off" else a
                idx[miss] = self.frame_index(src_sprite)[miss]
        elif mode == "edge_snapped" and hard is not None:
            x_lines, y_lines = fit_edge_cuts(hard, w, h, allow_warp=self.mapping["edge_snap_warp"]) if cuts is None else cuts
            sampled = sample_robust_cells(hard, x_lines, y_lines)
            s_cell_idx = self.frame_index(sampled)
            idx = np.full((h, w), -1, np.int64)
            has_cell = solid & (s_cell_idx >= 0)
            idx[has_cell] = s_cell_idx[has_cell]
            miss = solid & ~has_cell
            if miss.any():
                src_sprite = despill_rgba(a, family=family, max_px=self.mapping["despill_max_px"]) if family != "off" else a
                idx[miss] = self.frame_index(src_sprite)[miss]
        else:
            src_sprite = despill_rgba(a, family=family, max_px=self.mapping["despill_max_px"]) if family != "off" else a
            idx = self.frame_index(src_sprite)

        raw_cell = None
        if want_raw:
            if hard is not None:
                op = (hard[..., 3] >= 128).astype(np.float64)
                cov = area_resize(op, (h, w))
                denom = np.maximum(cov, 1e-6)
                raw_cell = np.zeros((h, w, 3), np.float32)
                for c in range(3):
                    raw_cell[..., c] = np.where(cov > 1e-6, area_resize(hard[..., c].astype(np.float64) * op, (h, w)) / denom, 0.0)
            else:
                if src_sprite is None:
                    src_sprite = despill_rgba(a, family=family, max_px=self.mapping["despill_max_px"]) if family != "off" else a
                raw_cell = src_sprite[..., :3].astype(np.float32)

        a[solid, :3] = self.rgb[idx[solid]]
        changed = np.zeros(idx.shape, bool)
        if sidx is not None and self.protects():
            cover = votes[self.small_idx] if votes is not None else cell_cover(sidx, self.small_idx, (h, w))
            pick = np.argmax(cover, 0)
            strength = np.take_along_axis(cover, pick[None], 0)[0]
            best = self.small_idx[pick]
            base_dark = np.zeros(idx.shape, bool)
            base_dark[solid] = self.dark[idx[solid]]
            changed = solid & (strength >= self.mapping["accent_cover"]) & ~base_dark & (best != idx)
            a[changed, :3] = self.rgb[best[changed]]
            idx[changed] = best[changed]
        if apply_despeckle and self.mapping["despeckle"]:
            a, idx = self._despeckle(a, idx)
        return a, idx, changed, votes, raw_cell

    def apply(self, frame, source=None, crop=None, sidx=None, cuts=None):
        """Recolour one sprite frame. `source` is the original-resolution frame the sprite was sampled from and
        `crop` its square crop box (or `sidx`, their `source_index`); small accent colours are then restored where
        they cover a cell."""
        a, _, changed, _, _ = self._apply_one(frame, source=source, crop=crop, sidx=sidx, cuts=cuts)
        return a, changed

    def apply_sequence(self, frames, sources=None, crop=None, sidxs=None):
        """Post-process a sequence of sprite frames with shared edge-snapped cuts, consistent auto-despill, and
        optional raw-gated temporal color lock + hysteresis. Returns (mapped_frames, changed_masks)."""
        n = len(frames)
        if not n:
            return [], []
        src_list = list(sources) if sources is not None else [None] * n
        sidx_list = list(sidxs) if sidxs is not None else [None] * n
        shapes = [np.asarray(f).shape[:2] for f in frames]
        uniform_shape = len(set(shapes)) == 1
        h0, w0 = shapes[0]

        family = self.mapping["despill"]
        if family == "auto":
            valid_src = [s for s in src_list if s is not None]
            if valid_src and crop is not None:
                idxs = np.linspace(0, len(valid_src) - 1, min(6, len(valid_src))).round().astype(int)
                x0, y0, x1, y1 = crop
                area_ratio = ((x1 - x0) * (y1 - y0)) / max(1, w0 * h0)
                scaled_px = max(1, int(round(self.mapping["despill_max_px"] * area_ratio)))
                sample_hard = []
                for i in dict.fromkeys(idxs.tolist()):
                    reg = np.asarray(valid_src[i])[y0:y1, x0:x1].copy()
                    reg[..., 3] = np.where(reg[..., 3] >= 128, 255, 0)
                    sample_hard.append(reg)
                family = detect_despill_family(sample_hard, max_px=scaled_px)
            else:
                idxs = np.linspace(0, n - 1, min(6, n)).round().astype(int)
                family = detect_despill_family([frames[i] for i in dict.fromkeys(idxs.tolist())],
                                               max_px=self.mapping["despill_max_px"])

        cuts = None
        if self.mapping["sample_mode"] == "edge_snapped" and crop is not None and uniform_shape and any(s is not None for s in src_list):
            if family != "off":
                valid_src = [s for s in src_list if s is not None]
                idxs = np.linspace(0, len(valid_src) - 1, min(6, len(valid_src))).round().astype(int)
                prep = [self._prepare_source(valid_src[i], crop, sprite_size=(h0, w0), despill_family=family)
                        for i in dict.fromkeys(idxs.tolist())]
                cuts = compute_shared_cuts(prep, None, (h0, w0), allow_warp=self.mapping["edge_snap_warp"])
            else:
                cuts = compute_shared_cuts(src_list, crop, (h0, w0), allow_warp=self.mapping["edge_snap_warp"])

        run_temporal = bool(self.mapping["temporal_lock"] and n >= 2 and uniform_shape)
        mapped, idxs_out, masks, votes_list = [], [], [], []
        raw_rgb = np.empty((n, h0, w0, 3), np.float32) if run_temporal else None
        for t, (frame, source, sidx) in enumerate(zip(frames, src_list, sidx_list)):
            a, idx, changed, votes, raw_cell = self._apply_one(
                frame, source=source, crop=crop, sidx=sidx, cuts=cuts, despill_family=family,
                apply_despeckle=not run_temporal, want_raw=run_temporal,
            )
            mapped.append(a)
            idxs_out.append(idx)
            masks.append(changed)
            if run_temporal:
                votes_list.append(votes)
                raw_rgb[t] = raw_cell

        if run_temporal:
            self._apply_temporal_lock(mapped, idxs_out, masks, votes_list, raw_rgb)
            if self.mapping["despeckle"]:
                for t in range(n):
                    mapped[t], idxs_out[t] = self._despeckle(mapped[t], idxs_out[t])
        return mapped, masks

    def _apply_temporal_lock(self, mapped, idxs_list, masks, votes_list, raw_rgb):
        """Raw-gated temporal color lock on low-motion hold runs plus optional 1-frame flicker hysteresis."""
        n = len(mapped)
        h, w = idxs_list[0].shape
        k_out = len(self.output)
        idxs = np.stack(idxs_list, axis=0)  # (n, h, w)
        solid = idxs >= 0
        is_dark = self.dark
        is_small = np.zeros(k_out, bool)
        if self.protects():
            is_small[self.small_idx] = True

        def _norm_votes(v):
            vsum = v.sum(axis=0)
            return np.where(vsum[None] > 1e-9, v / np.maximum(vsum[None], np.float32(1e-9)), np.float32(0.0)).astype(
                np.float32, copy=False
            )

        drgb = np.empty((n - 1, h, w), np.float32)
        tv = np.zeros((n - 1, h, w), np.float32)
        raw_energy = np.full(n - 1, 255.0, np.float32)
        prev_prob = _norm_votes(votes_list[0]) if votes_list[0] is not None else None
        for t in range(1, n):
            drgb[t - 1] = np.mean(np.abs(raw_rgb[t] - raw_rgb[t - 1]), axis=-1)
            overlap = solid[t - 1] & solid[t]
            if overlap.any():
                raw_energy[t - 1] = float(drgb[t - 1][overlap].mean())
            curr_prob = _norm_votes(votes_list[t]) if votes_list[t] is not None else None
            if prev_prob is not None and curr_prob is not None:
                tv[t - 1] = np.float32(0.5) * np.abs(curr_prob - prev_prob).sum(axis=0)
            prev_prob = curr_prob

        motion_max = self.mapping["temporal_motion_max"]
        tv_max = self.mapping["temporal_tv_max"]
        drgb_thresh = max(8.0, 2.2 * motion_max)

        # Detect contiguous low-motion hold runs [s..e] (inclusive, length >= 2).
        runs = []
        t = 0
        while t < n - 1:
            if raw_energy[t] <= motion_max:
                s = t
                while t < n - 1 and raw_energy[t] <= motion_max:
                    t += 1
                runs.append((s, t))
            else:
                t += 1

        use_votes = self.mapping["sample_mode"] == "mode_vote"
        locked = np.zeros((n, h, w), bool)
        for s, e in runs:
            run_idxs = idxs[s:e + 1]
            all_solid = solid[s:e + 1].all(axis=0)
            varies = all_solid & (run_idxs != run_idxs[0:1]).any(axis=0)
            if not varies.any():
                continue
            max_drgb = drgb[s:e].max(axis=0)
            max_tv = tv[s:e].max(axis=0)
            lock_mask = varies & (max_drgb <= drgb_thresh) & (max_tv <= tv_max)
            if not lock_mask.any():
                continue
            ys, xs = np.nonzero(lock_mask)
            have_votes = use_votes and all(votes_list[ti] is not None for ti in range(s, e + 1))
            if have_votes:
                agg = np.zeros((k_out, len(ys)), np.float32)
                for ti in range(s, e + 1):
                    agg += votes_list[ti][:, ys, xs]
                agg_sum = agg.sum(axis=0)
                winners = np.argmax(agg, axis=0)
                # Fallback for fringe cells with zero hardened source votes: mode of mapped indices.
                no_vote = agg_sum <= 0
                if no_vote.any():
                    for pos in np.flatnonzero(no_vote):
                        vals, cnts = np.unique(run_idxs[:, ys[pos], xs[pos]], return_counts=True)
                        winners[pos] = vals[np.argmax(cnts)]
            else:
                winners = np.empty(len(ys), np.int64)
                for pos in range(len(ys)):
                    vals, cnts = np.unique(run_idxs[:, ys[pos], xs[pos]], return_counts=True)
                    winners[pos] = vals[np.argmax(cnts)]
            for ti in range(s, e + 1):
                old = idxs[ti, ys, xs]
                can = (
                    (winners != old)
                    & (is_dark[old] == is_dark[winners])
                    & (~((masks[ti][ys, xs] | is_small[old]) & (~is_small[winners])))
                )
                if can.any():
                    ky, kx, kw = ys[can], xs[can], winners[can]
                    idxs[ti, ky, kx] = kw
                    mapped[ti][ky, kx, :3] = self.rgb[kw]
                    masks[ti][ky, kx] = is_small[kw]
                settled = can | (winners == old)
                if settled.any():
                    locked[ti, ys[settled], xs[settled]] = True

        if self.mapping["temporal_hysteresis"]:
            for t in range(1, n):
                cand = (
                    (~locked[t])
                    & solid[t - 1]
                    & solid[t]
                    & (idxs[t] != idxs[t - 1])
                    & (drgb[t - 1] <= 1.5)
                    & (tv[t - 1] <= 0.30)
                )
                if not cand.any():
                    continue
                ys, xs = np.nonzero(cand)
                prev_i = idxs[t - 1, ys, xs]
                curr_i = idxs[t, ys, xs]
                allowed = (
                    (is_dark[curr_i] == is_dark[prev_i])
                    & (~((masks[t][ys, xs] | is_small[curr_i]) & (~is_small[prev_i])))
                )
                if not allowed.any():
                    continue
                ys, xs, prev_i, curr_i = ys[allowed], xs[allowed], prev_i[allowed], curr_i[allowed]
                vt = votes_list[t] if use_votes else None
                if vt is not None:
                    vsum_cand = vt[:, ys, xs].sum(axis=0)
                    prev_p = np.where(
                        vsum_cand > 1e-9,
                        vt[prev_i, ys, xs] / np.maximum(vsum_cand, np.float32(1e-9)),
                        np.float32(0.0),
                    )
                    keep = prev_p >= 0.25
                else:
                    pix_lab = oklab(raw_rgb[t, ys, xs])
                    keep = delta(pix_lab, self.lab[prev_i]) <= delta(pix_lab, self.lab[curr_i]) + 3.0
                if keep.any():
                    ky, kx, kp = ys[keep], xs[keep], prev_i[keep]
                    idxs[t, ky, kx] = kp
                    mapped[t][ky, kx, :3] = self.rgb[kp]
                    masks[t][ky, kx] = is_small[kp]

        for t in range(n):
            idxs_list[t] = idxs[t]

    def _despeckle(self, a, idx):
        """Single pixels unlike all four solid neighbours take the most common neighbour colour (not outline, not accents)."""
        h, w = idx.shape
        pad = np.pad(idx, 1, constant_values=-1)
        nb = np.stack([pad[:-2, 1:-1], pad[2:, 1:-1], pad[1:-1, :-2], pad[1:-1, 2:]])
        solid_nb = nb >= 0
        lonely = (idx >= 0) & (solid_nb.sum(0) >= 3) & ~(nb == idx[None]).any(0)
        keep = np.zeros(len(self.output), bool)
        keep[self.dark] = True
        keep[self.small_idx] = True
        lonely &= ~keep[np.clip(idx, 0, None)]
        for y, x in zip(*np.nonzero(lonely)):
            vals = nb[:, y, x][nb[:, y, x] >= 0]
            v, c = np.unique(vals, return_counts=True)
            idx[y, x] = v[np.argmax(c)]
            a[y, x, :3] = self.rgb[idx[y, x]]
        return a, idx


def colour_table(frames, limit=16384):
    """Exact unique sprite colours, most frequent first, as columns (hex, share, flat OKLab) so a whole clip fits
    in one reply; `rest` is the share of colours past the limit."""
    k = np.concatenate([keys(np.asarray(f)[np.asarray(f)[..., 3] > 0][:, :3]) for f in frames])
    if not len(k):
        return {"rgb": [], "share": [], "lab": [], "rest": 0.0}
    uniq, counts = np.unique(k, return_counts=True)
    order = np.argsort(-counts, kind="stable")[:limit]
    rgb = unkey(uniq[order])
    total = counts.sum()
    return {"rgb": [hexc(c) for c in rgb], "share": np.round(counts[order] / total, 7).tolist(),
            "lab": np.round(oklab(rgb), 4).ravel().tolist(), "rest": round(float(counts[order].sum() / total * -1 + 1), 6)}


def gpl(name, colors):
    lines = ["GIMP Palette", f"Name: {name}", "Columns: 8", "#"]
    for c in colors:
        r, g, b = parse_hex(c)
        lines.append(f"{r:3d} {g:3d} {b:3d}\t{c}")
    return "\n".join(lines) + "\n"
