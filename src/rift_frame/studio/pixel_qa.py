"""Pure NumPy + Pillow quality-assurance metrics, gates, and comparison helpers for Rift Frame sprites.

Measures silhouette integrity, palette accuracy, OKLab fidelity, outline preservation, temporal flicker,
chroma-key boundary spill (with component-size protection for interior accents and large props), and
non-integer nearest-neighbor mixel artifacts.
"""
import copy
from pathlib import Path
import time

import numpy as np
from PIL import Image, ImageDraw

from . import stabilize
from .aw import direct, sample
from .postprocess import engine as pp

DEFAULT_OUTLINE_LIGHTNESS = float(pp.AUTO["mapping"]["outline_lightness"])
DEFAULT_PROTECT_MIN_PX = 12

DEFAULT_GATES = {
    "max_empty_frames": 0,
    "max_semi_transparent_px": 0,
    "max_off_palette_px": 0,
    "min_alpha_iou": 0.90,
    "max_oklab_err": 8.0,
    "max_boundary_spill_px": 0,
    "max_one_frame_flicker_per_frame": 150.0,
    "min_accent_px": 1,
}

GATE_PRESETS = {
    "strict": {
        "max_empty_frames": 0,
        "max_border_touch_frames": 0,
        "max_semi_transparent_px": 0,
        "max_off_palette_px": 0,
        "min_alpha_iou": 0.95,
        "max_oklab_err": 5.0,
        "max_boundary_spill_px": 0,
        "max_one_frame_flicker_per_frame": 25.0,
        "min_accent_px": 1,
        "max_uneven_run_score": 0.35,
    },
    "pixel": {
        "max_empty_frames": 0,
        "max_semi_transparent_px": 0,
        "max_off_palette_px": 0,
        "min_alpha_iou": 0.92,
        "max_oklab_err": 6.5,
        "max_boundary_spill_px": 0,
        "max_one_frame_flicker_per_frame": 80.0,
        "min_accent_px": 1,
        "max_uneven_run_score": 0.45,
    },
    "anime": {
        "max_empty_frames": 0,
        "max_semi_transparent_px": 0,
        "max_off_palette_px": 0,
        "min_alpha_iou": 0.90,
        "max_oklab_err": 9.0,
        "max_boundary_spill_px": 4,
        "max_one_frame_flicker_per_frame": 160.0,
        "min_accent_px": 1,
    },
}

_GATE_SPEC = {
    "max_empty_frames": (("silhouette", "empty_frames"), "<="),
    "max_border_touch_frames": (("silhouette", "border_touch_frames"), "<="),
    "max_semi_transparent_px": (("silhouette", "semi_transparent_px"), "<="),
    "max_area_cv": (("silhouette", "area_cv"), "<="),
    "min_alpha_iou": (("silhouette", "min_alpha_iou"), ">="),
    "min_mean_alpha_iou": (("silhouette", "mean_alpha_iou"), ">="),
    "max_off_palette_px": (("color", "off_palette_px"), "<="),
    "max_oklab_err": (("color", "mean_oklab_err"), "<="),
    "max_p95_oklab_err": (("color", "p95_oklab_err"), "<="),
    "min_outline_dark_ratio": (("color", "outline_dark_ratio"), ">="),
    "min_accent_px": (("color", "min_accent_px"), ">="),
    "max_boundary_spill_px": (("spill", "active_boundary_spill_px"), "<="),
    "max_boundary_green_spill_px": (("spill", "boundary_green_spill_px"), "<="),
    "max_boundary_magenta_spill_px": (("spill", "boundary_magenta_spill_px"), "<="),
    "max_one_frame_flicker_px": (("temporal", "one_frame_flicker_px"), "<="),
    "max_one_frame_flicker_per_frame": (("temporal", "one_frame_flicker_per_frame"), "<="),
    "max_quiet_third_changed_px": (("temporal", "quiet_third_changed_px"), "<="),
    "max_uneven_run_score": (("mixel", "uneven_run_score"), "<="),
}


# ---------------------------------------------------------------- helpers

def _to_rgba_array(frame):
    if isinstance(frame, Image.Image):
        return np.asarray(frame.convert("RGBA"), dtype=np.uint8)
    arr = np.asarray(frame)
    if arr.ndim != 3 or arr.shape[2] not in (3, 4):
        raise ValueError(f"Expected HxWx3 or HxWx4 frame, got shape {arr.shape}")
    if arr.shape[2] == 3:
        alpha = np.full(arr.shape[:2] + (1,), 255, dtype=np.uint8)
        arr = np.concatenate([arr.astype(np.uint8), alpha], axis=-1)
    else:
        arr = arr.astype(np.uint8)
    return arr


def _to_rgba_image(frame):
    if isinstance(frame, Image.Image):
        return frame.convert("RGBA")
    return Image.fromarray(_to_rgba_array(frame), "RGBA")


def _stack_frames(frames):
    items = list(frames)
    if not items:
        raise ValueError("Expected at least one frame")
    arrays = [_to_rgba_array(f) for f in items]
    shape = arrays[0].shape
    if any(a.shape != shape for a in arrays):
        raise ValueError("All frames in a sequence must share the same size")
    return np.stack(arrays, axis=0)


def _default_crop(width, height):
    side = min(width, height)
    x0 = (width - side) // 2
    y0 = (height - side) // 2
    return (x0, y0, x0 + side, y0 + side)


def _box_downsample(raw_frames, target_wh, crop=None):
    w, h = target_wh
    out = []
    for raw in raw_frames:
        img = _to_rgba_image(raw)
        box = tuple(crop) if crop is not None else _default_crop(img.width, img.height)
        if w == h and (box[2] - box[0]) == (box[3] - box[1]):
            out.append(_to_rgba_array(sample.sample(img, w, box)[0]))
        else:
            pixels = np.array(img.crop(box).resize((w, h), Image.Resampling.BOX), dtype=np.uint8)
            pixels[..., 3] = np.where(pixels[..., 3] >= 128, 255, 0).astype(np.uint8)
            pixels[pixels[..., 3] == 0, :3] = 0
            out.append(pixels)
    return np.stack(out, axis=0)


def _parse_palette_keys(palette):
    rgbs = []
    for entry in palette:
        if isinstance(entry, str):
            rgbs.append(pp.parse_hex(entry))
        else:
            rgb = tuple(int(v) for v in entry[:3])
            if len(rgb) != 3 or any(not 0 <= c <= 255 for c in rgb):
                raise ValueError(f"Invalid RGB palette entry: {entry!r}")
            rgbs.append(rgb)
    if not rgbs:
        return np.zeros(0, dtype=np.int64)
    return np.unique(pp.keys(np.array(rgbs, dtype=np.int64)))


def _boundary_mask(solid):
    """4-connected 1px outer boundary of a 2D boolean silhouette (canvas exterior counts as empty)."""
    pad = np.pad(solid, 1, constant_values=False)
    interior = pad[:-2, 1:-1] & pad[2:, 1:-1] & pad[1:-1, :-2] & pad[1:-1, 2:]
    return solid & ~interior


def _chroma_masks(frame_rgba):
    """Identify candidate green-screen and magenta-screen pixels inside opaque regions."""
    solid = frame_rgba[..., 3] > 0
    green = np.zeros(solid.shape, dtype=bool)
    magenta = np.zeros(solid.shape, dtype=bool)
    if not solid.any():
        return green, magenta

    rgb = frame_rgba[solid, :3].astype(np.int16)
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    lab = pp.oklab(rgb)
    chroma = np.hypot(lab[:, 1], lab[:, 2])

    is_green = (
        (g >= 60)
        & ((g - np.maximum(r, b)) >= 22)
        & (chroma >= 0.06)
        & (lab[:, 1] < -0.04)
        & (lab[:, 2] >= 0.02)
        & (lab[:, 2] >= -0.35 * lab[:, 1])
    )
    min_rb = np.minimum(r, b)
    max_rb = np.maximum(r, b)
    is_magenta = (
        (min_rb >= 60)
        & ((min_rb - g) >= 20)
        & (min_rb * 100 >= max_rb * 65)
        & (chroma >= 0.06)
        & ((max_rb >= 90) | (((min_rb - g) >= 28) & (chroma >= 0.08)))
        & (lab[:, 1] > 0.04)
        & (lab[:, 2] < -0.02)
    )

    green[solid] = is_green
    magenta[solid] = is_magenta
    return green, magenta


def _boundary_spill_components(chroma_mask, boundary, protect_min_px):
    """Count pixels and 8-connected components touching `boundary` with size < `protect_min_px`."""
    if not chroma_mask.any() or not (chroma_mask & boundary).any():
        return 0, 0
    labels, sizes = stabilize.label(chroma_mask)
    touching = np.unique(labels[chroma_mask & boundary])
    touching = touching[touching > 0]
    if not len(touching):
        return 0, 0
    small_ids = touching[sizes[touching] < protect_min_px]
    if not len(small_ids):
        return 0, 0
    return int(sizes[small_ids].sum()), int(len(small_ids))


def _scanline_uneven_runs(frame_rgba):
    """Count off-by-one consecutive short run pairs across horizontal and vertical opaque spans."""
    solid = frame_rgba[..., 3] > 0
    if not solid.any():
        return 0, 0
    color_grid = np.full(solid.shape, -1, dtype=np.int64)
    color_grid[solid] = pp.keys(frame_rgba[solid, :3])

    uneven = 0
    total = 0
    for grid in (color_grid, color_grid.T):
        # Append -1 sentinel to each row so runs never bridge across scanlines.
        padded = np.pad(grid, ((0, 0), (0, 1)), constant_values=-1)
        flat = padded.ravel()
        change = np.empty(len(flat) + 1, dtype=bool)
        change[0] = True
        change[-1] = True
        change[1:-1] = flat[1:] != flat[:-1]
        idx = np.flatnonzero(change)
        starts = idx[:-1]
        ends = idx[1:]
        lengths = ends - starts
        vals = flat[starts]
        if len(vals) < 2:
            continue
        both_opaque = (vals[:-1] >= 0) & (vals[1:] >= 0)
        pair_count = int(both_opaque.sum())
        if not pair_count:
            continue
        r_a = lengths[:-1]
        r_b = lengths[1:]
        flagged = (
            both_opaque
            & (np.minimum(r_a, r_b) >= 2)
            & (np.maximum(r_a, r_b) <= 6)
            & (np.abs(r_a - r_b) == 1)
        )
        if len(vals) >= 3:
            tri_opaque = (vals[:-2] >= 0) & (vals[1:-1] >= 0) & (vals[2:] >= 0)
            r0, r1, r2 = lengths[:-2], lengths[1:-1], lengths[2:]
            osc = tri_opaque & (
                ((r0 == 1) & (r1 == 2) & (r2 == 1))
                | ((r0 == 2) & (r1 == 1) & (r2 == 2))
            )
            flagged[:-1] |= osc
            flagged[1:] |= osc
        uneven += int(flagged.sum())
        total += pair_count
    return uneven, total


def _normalize_key_family(key_family):
    if key_family is None:
        return None
    value = str(key_family).strip().lower()
    if value not in ("green", "magenta", "none"):
        raise ValueError(f"Unsupported key_family: {key_family!r} (expected 'green', 'magenta', 'none', or None)")
    return value


# ---------------------------------------------------------------- metrics

def measure_sequence(
    frames,
    *,
    reference=None,
    raw_frames=None,
    crop=None,
    palette=None,
    accent_fn=None,
    key_family=None,
    protect_min_px=DEFAULT_PROTECT_MIN_PX,
    outline_lightness=DEFAULT_OUTLINE_LIGHTNESS,
):
    """Measure silhouette, color, temporal, spill, and mixel QA metrics on a sprite sequence.

    Note: `mean_oklab_err` and `p95_oklab_err` are measured in OKLab ΔE (`engine.delta`, Euclidean * 100)
    over pixels opaque in both the candidate and reference frames.
    """
    stack = _stack_frames(frames)
    n, h, w, _ = stack.shape
    kf = _normalize_key_family(key_family)

    # Normalize RGB to 0 on fully transparent pixels for fair temporal comparisons.
    alpha = stack[..., 3]
    solid = alpha > 0
    norm = stack.copy()
    norm[~solid] = 0

    # --- silhouette ---
    areas = solid.sum(axis=(1, 2)).astype(np.float64)
    empty_frames = int((areas == 0).sum())
    border_touch = solid[:, 0, :].any(axis=1) | solid[:, -1, :].any(axis=1) | solid[:, :, 0].any(axis=1) | solid[:, :, -1].any(axis=1)
    border_touch_frames = int(border_touch.sum())
    semi_transparent_px = int(((alpha > 0) & (alpha < 255)).sum())
    mean_area = float(areas.mean())
    area_cv = float(areas.std() / mean_area) if mean_area > 0 else 0.0

    silhouette = {
        "empty_frames": empty_frames,
        "border_touch_frames": border_touch_frames,
        "semi_transparent_px": semi_transparent_px,
        "area_cv": round(area_cv, 6),
    }

    # Reference stack (explicit `reference` takes priority; fallback to box-downsampled `raw_frames`).
    ref_stack = None
    if reference is not None:
        ref_stack = _stack_frames(reference)
        if ref_stack.shape[:3] != (n, h, w):
            raise ValueError(f"Reference shape {ref_stack.shape[:3]} does not match frames {(n, h, w)}")
    elif raw_frames is not None:
        raw_list = list(raw_frames)
        if len(raw_list) != n:
            raise ValueError(f"raw_frames length ({len(raw_list)}) must match frames length ({n})")
        ref_stack = _box_downsample(raw_list, (w, h), crop=crop)

    if ref_stack is not None:
        ref_solid = ref_stack[..., 3] > 0
        ious = []
        for t in range(n):
            union = int((solid[t] | ref_solid[t]).sum())
            inter = int((solid[t] & ref_solid[t]).sum())
            ious.append(inter / union if union else 1.0)
        silhouette["mean_alpha_iou"] = round(float(np.mean(ious)), 6)
        silhouette["min_alpha_iou"] = round(float(np.min(ious)), 6)

    # --- color ---
    all_opaque_rgb = stack[solid, :3]
    if len(all_opaque_rgb):
        all_keys = pp.keys(all_opaque_rgb)
        unique_colors = int(len(np.unique(all_keys)))
    else:
        all_keys = np.zeros(0, dtype=np.int64)
        unique_colors = 0

    boundary_total = 0
    boundary_dark = 0
    for t in range(n):
        bmask = _boundary_mask(solid[t])
        bcount = int(bmask.sum())
        if bcount:
            boundary_total += bcount
            blab = pp.oklab(stack[t][bmask, :3])
            boundary_dark += int((blab[:, 0] < outline_lightness).sum())

    color = {
        "unique_colors": unique_colors,
        "outline_dark_ratio": round(boundary_dark / boundary_total, 6) if boundary_total else 0.0,
    }

    if palette is not None:
        pal_keys = _parse_palette_keys(palette)
        if len(all_keys):
            color["off_palette_px"] = int((~np.isin(all_keys, pal_keys)).sum())
        else:
            color["off_palette_px"] = 0

    if ref_stack is not None:
        overlap = solid & (ref_stack[..., 3] > 0)
        if overlap.any():
            cand_lab = pp.oklab(stack[overlap, :3])
            ref_lab = pp.oklab(ref_stack[overlap, :3])
            errs = pp.delta(cand_lab, ref_lab)
            color["mean_oklab_err"] = round(float(errs.mean()), 6)
            color["p95_oklab_err"] = round(float(np.percentile(errs, 95)), 6)
        else:
            color["mean_oklab_err"] = 0.0 if (not solid.any() and not (ref_stack[..., 3] > 0).any()) else 100.0
            color["p95_oklab_err"] = color["mean_oklab_err"]

    if accent_fn is not None:
        accent_counts = []
        for t in range(n):
            res = accent_fn(stack[t])
            if isinstance(res, (int, float, np.integer, np.floating)) and not isinstance(res, bool):
                accent_counts.append(int(res))
            else:
                mask = np.asarray(res, dtype=bool)
                if mask.shape != (h, w):
                    raise ValueError(f"accent_fn returned mask with shape {mask.shape}, expected {(h, w)}")
                accent_counts.append(int((mask & solid[t]).sum()))
        color["mean_accent_px"] = round(float(np.mean(accent_counts)), 4)
        color["min_accent_px"] = int(np.min(accent_counts))

    # --- temporal ---
    if n >= 2:
        edge_changed = (norm[1:] != norm[:-1]).any(axis=-1).sum(axis=(1, 2))
        sorted_edges = np.sort(edge_changed)
        third = max(1, len(sorted_edges) // 3)
        sil_changed = (solid[1:] != solid[:-1]).sum(axis=(1, 2))
        mean_changed_px = float(edge_changed.mean())
        quiet_third_changed_px = float(sorted_edges[:third].mean())
        max_changed_px = int(edge_changed.max())
        total_changed_px = int(edge_changed.sum())
        silhouette_changed_px = float(sil_changed.mean())
    else:
        mean_changed_px = 0.0
        quiet_third_changed_px = 0.0
        max_changed_px = 0
        total_changed_px = 0
        silhouette_changed_px = 0.0

    one_frame_flicker_px = 0
    if n >= 3:
        exact_aba = (norm[:-2] == norm[2:]).all(axis=-1) & (norm[1:-1] != norm[:-2]).any(axis=-1)
        alpha_aba = (solid[:-2] == solid[2:]) & (solid[1:-1] != solid[:-2])
        one_frame_flicker_px = int((exact_aba | alpha_aba).sum())
    one_frame_flicker_per_frame = float(one_frame_flicker_px / (n - 2)) if n >= 3 else 0.0

    temporal = {
        "mean_changed_px": round(mean_changed_px, 4),
        "quiet_third_changed_px": round(quiet_third_changed_px, 4),
        "max_changed_px": max_changed_px,
        "total_changed_px": total_changed_px,
        "one_frame_flicker_px": one_frame_flicker_px,
        "one_frame_flicker_per_frame": round(one_frame_flicker_per_frame, 4),
        "silhouette_changed_px": round(silhouette_changed_px, 4),
    }

    # --- spill ---
    green_px = 0
    green_comps = 0
    magenta_px = 0
    magenta_comps = 0
    for t in range(n):
        if not solid[t].any():
            continue
        bmask = _boundary_mask(solid[t])
        gmask, mmask = _chroma_masks(stack[t])
        gp, gc = _boundary_spill_components(gmask, bmask, protect_min_px)
        mp, mc = _boundary_spill_components(mmask, bmask, protect_min_px)
        green_px += gp
        green_comps += gc
        magenta_px += mp
        magenta_comps += mc

    if kf == "green":
        active_spill = green_px
    elif kf == "magenta":
        active_spill = magenta_px
    elif kf == "none":
        active_spill = 0
    else:
        active_spill = green_px + magenta_px

    spill = {
        "key_family": kf,
        "protect_min_px": int(protect_min_px),
        "boundary_green_spill_px": green_px,
        "boundary_green_components": green_comps,
        "boundary_magenta_spill_px": magenta_px,
        "boundary_magenta_components": magenta_comps,
        "active_boundary_spill_px": active_spill,
    }

    # --- mixel ---
    uneven_sum = 0
    pair_sum = 0
    for t in range(n):
        u, p = _scanline_uneven_runs(stack[t])
        uneven_sum += u
        pair_sum += p
    mixel = {
        "uneven_run_score": round(uneven_sum / pair_sum, 6) if pair_sum else 0.0,
    }

    return {
        "frame_count": n,
        "size": [w, h],
        "silhouette": silhouette,
        "color": color,
        "temporal": temporal,
        "spill": spill,
        "mixel": mixel,
    }


# ---------------------------------------------------------------- gates

def evaluate_gates(metrics, gates=None):
    """Evaluate quantitative QA thresholds against a `measure_sequence` metrics dict."""
    if isinstance(gates, str):
        if gates not in GATE_PRESETS:
            raise ValueError(f"Unknown gate preset: {gates!r} (expected one of {sorted(GATE_PRESETS)})")
        active = dict(GATE_PRESETS[gates])
    elif gates is None:
        active = dict(DEFAULT_GATES)
    else:
        active = dict(gates)

    checks = []
    failures = []
    for gate_name, threshold in active.items():
        if threshold is None:
            continue
        if gate_name not in _GATE_SPEC:
            raise ValueError(f"Unknown QA gate: {gate_name!r}")
        (section, field), op = _GATE_SPEC[gate_name]
        sec_dict = metrics.get(section) or {}
        if field not in sec_dict or sec_dict[field] is None:
            continue
        actual = sec_dict[field]
        passed = (actual <= threshold) if op == "<=" else (actual >= threshold)
        metric_path = f"{section}.{field}"
        checks.append({
            "gate": gate_name,
            "metric": metric_path,
            "actual": actual,
            "op": op,
            "threshold": threshold,
            "passed": bool(passed),
        })
        if not passed:
            failures.append(f"{gate_name}: {metric_path}={actual} fails {op} {threshold}")

    return {
        "passed": len(failures) == 0,
        "failures": failures,
        "checks": checks,
    }


# ---------------------------------------------------------------- pipelines

DEFAULT_PRESET_IDS = ("auto", "crisp-pixel", "edge-pixel", "clean-key")
_BASE_PIPELINES = ("box", "box_stabilize", "nearest")


def _harden_rgba(image):
    data = np.asarray(image.convert("RGBA")).copy()
    data[..., 3] = (data[..., 3] >= 128).astype(np.uint8) * 255
    data[data[..., 3] == 0, :3] = 0
    return Image.fromarray(data, "RGBA")


def _deep_merge(base, overrides):
    merged = copy.deepcopy(base)
    if not overrides:
        return merged
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def preset_pipeline_name(preset_id):
    """Map a built-in postprocess preset id (e.g. 'crisp-pixel') to its pipeline key ('post_crisp_pixel')."""
    return f"post_{str(preset_id).strip().replace('-', '_')}"


def _resolve_preset_profile(preset_id, overrides=None):
    if isinstance(preset_id, dict):
        base = copy.deepcopy(preset_id)
    elif hasattr(pp, "builtin_profile"):
        base = pp.builtin_profile(preset_id)
    elif preset_id == "auto":
        base = pp.auto_profile()
    else:
        raise ValueError(f"Postprocess engine does not provide built-in preset {preset_id!r}")
    merged = _deep_merge(base, overrides)
    return pp.normalize(merged)


def _square_crop_for(image):
    if image.width == image.height:
        return (0, 0, image.width, image.height)
    return _default_crop(image.width, image.height)


def _frame_crop(image, precropped=False):
    if precropped:
        return (0, 0, image.width, image.height)
    return _square_crop_for(image)


def _run_base_pipeline(base, raw_frames, target_size, *, loop=False, precropped=False):
    if base == "nearest":
        out = []
        for frame in raw_frames:
            hard = _harden_rgba(frame)
            out.append(direct.resize_frame(hard, _frame_crop(hard, precropped), target_size))
        return out
    if base == "box":
        return [sample.sample(f, target_size, _frame_crop(f, precropped))[0] for f in raw_frames]
    if base == "box_stabilize":
        box_frames = [sample.sample(f, target_size, _frame_crop(f, precropped))[0] for f in raw_frames]
        if len(raw_frames) < 2:
            return box_frames

        def _load_square(i):
            frame = raw_frames[i]
            if not precropped:
                return frame.crop(_square_crop_for(frame))
            if frame.width == frame.height:
                return frame
            side = max(frame.width, frame.height)
            return frame.resize((side, side), Image.Resampling.BILINEAR)

        return stabilize.stabilize(
            _load_square,
            {target_size: box_frames},
            loop=loop,
            use_box=True,
        )[target_size]
    raise ValueError(f"Unsupported base pipeline: {base!r} (expected one of {_BASE_PIPELINES})")


def _apply_postprocess(sprites, raw_frames, master_image, profile, *, precropped=False):
    if not sprites:
        return [], []
    prof = pp.normalize(profile) if profile is not None else pp.auto_profile()
    state = pp.extract([master_image], prof, sprites=sprites)
    mapper = pp.Mapper(prof, state)
    sources = list(raw_frames) if raw_frames is not None else None
    if hasattr(mapper, "apply_sequence"):
        crop = _frame_crop(sources[0], precropped) if sources else None
        mapped, _ = mapper.apply_sequence(sprites, sources=sources, crop=crop)
        out = [_to_rgba_image(frame) for frame in mapped]
    else:
        out = []
        for sprite, src in zip(sprites, sources or [None] * len(sprites)):
            crop = _frame_crop(src, precropped) if src is not None else None
            recolored, _ = mapper.apply(sprite, source=src, crop=crop)
            out.append(_to_rgba_image(recolored))
    return out, list(mapper.used)


def preset_pipeline(master, preset_id, *, overrides=None, base="box", loop=False):
    """Build a QA pipeline callable for any built-in postprocess preset with optional parameter overrides."""
    if base not in _BASE_PIPELINES:
        raise ValueError(f"Unsupported base pipeline: {base!r} (expected one of {_BASE_PIPELINES})")
    default_master = _to_rgba_image(master) if master is not None else None
    resolved_profile = _resolve_preset_profile(preset_id, overrides=overrides)

    def pipe(raw_frames, master_img, target_size, *, precropped=False):
        base_frames = _run_base_pipeline(base, raw_frames, target_size, loop=loop, precropped=precropped)
        ref_master = _to_rgba_image(master_img) if master_img is not None else (default_master or raw_frames[0])
        out, used_palette = _apply_postprocess(
            base_frames,
            raw_frames,
            ref_master,
            resolved_profile,
            precropped=precropped,
        )
        pipe.last_palette = used_palette
        return out

    pipe.last_palette = None
    pipe.preset_id = preset_id
    pipe.profile = resolved_profile
    pipe._accepts_precropped = True
    return pipe


def postprocess_preset_pipelines(master, *, presets=None, base="box", loop=False):
    """Build pipelines for built-in postprocess presets using `pp.extract` + `Mapper.apply_sequence`."""
    ids = tuple(presets) if presets is not None else tuple(getattr(pp, "BUILTIN_IDS", DEFAULT_PRESET_IDS))
    return {
        preset_pipeline_name(preset_id): preset_pipeline(master, preset_id, base=base, loop=loop)
        for preset_id in ids
    }


def builtin_pipelines(master, *, loop=False, profile=None):
    """Standard Rift Frame resize/stabilize/postprocess pipelines ready for `compare_pipelines`."""
    default_master = _to_rgba_image(master) if master is not None else None

    def nearest_pipe(raw_frames, master_img, target_size, *, precropped=False):
        return _run_base_pipeline("nearest", raw_frames, target_size, loop=loop, precropped=precropped)

    def box_pipe(raw_frames, master_img, target_size, *, precropped=False):
        return _run_base_pipeline("box", raw_frames, target_size, loop=loop, precropped=precropped)

    def box_stabilize_pipe(raw_frames, master_img, target_size, *, precropped=False):
        return _run_base_pipeline("box_stabilize", raw_frames, target_size, loop=loop, precropped=precropped)

    def box_postprocess_pipe(raw_frames, master_img, target_size, *, precropped=False):
        box_frames = box_pipe(raw_frames, master_img, target_size, precropped=precropped)
        ref_master = _to_rgba_image(master_img) if master_img is not None else (default_master or raw_frames[0])
        out, used_palette = _apply_postprocess(
            box_frames,
            raw_frames,
            ref_master,
            profile,
            precropped=precropped,
        )
        box_postprocess_pipe.last_palette = used_palette
        return out

    def box_stabilize_postprocess_pipe(raw_frames, master_img, target_size, *, precropped=False):
        stab_frames = box_stabilize_pipe(raw_frames, master_img, target_size, precropped=precropped)
        ref_master = _to_rgba_image(master_img) if master_img is not None else (default_master or raw_frames[0])
        out, used_palette = _apply_postprocess(
            stab_frames,
            raw_frames,
            ref_master,
            profile,
            precropped=precropped,
        )
        box_stabilize_postprocess_pipe.last_palette = used_palette
        return out

    box_postprocess_pipe.last_palette = None
    box_stabilize_postprocess_pipe.last_palette = None
    for fn in (
        nearest_pipe,
        box_pipe,
        box_stabilize_pipe,
        box_postprocess_pipe,
        box_stabilize_postprocess_pipe,
    ):
        fn._accepts_precropped = True

    pipelines = {
        "nearest": nearest_pipe,
        "box": box_pipe,
        "box_stabilize": box_stabilize_pipe,
        "box_postprocess": box_postprocess_pipe,
        "box_stabilize_postprocess": box_stabilize_postprocess_pipe,
    }
    if hasattr(pp, "builtin_profile"):
        pipelines.update(postprocess_preset_pipelines(default_master, loop=loop))
    else:
        pipelines["post_auto"] = preset_pipeline(default_master, "auto", loop=loop)
    return pipelines


def compare_pipelines(
    raw_frames,
    master,
    pipelines,
    *,
    target_size=128,
    crop=None,
    palette=None,
    accent_fn=None,
    key_family=None,
    gates=None,
    protect_min_px=DEFAULT_PROTECT_MIN_PX,
):
    """Run named pipelines on the same raw frames, time them, and evaluate metrics against a BOX reference."""
    raw_images = [_to_rgba_image(f) for f in raw_frames]
    if not raw_images:
        raise ValueError("Expected at least one raw frame")
    src_w, src_h = raw_images[0].size
    if any(img.size != (src_w, src_h) for img in raw_images):
        raise ValueError("All raw frames must share one canvas size")

    crop_box = tuple(crop) if crop is not None else _default_crop(src_w, src_h)
    cropped_raw = [img.crop(crop_box) for img in raw_images]

    master_img = _to_rgba_image(master) if master is not None else raw_images[0]
    if master_img.size == (src_w, src_h):
        cropped_master = master_img.crop(crop_box)
    else:
        m_crop = _default_crop(master_img.width, master_img.height)
        cropped_master = master_img.crop(m_crop)

    box_ref = [sample.sample(f, target_size, (0, 0, f.width, f.height))[0] for f in cropped_raw]

    results = {}
    outputs = {}
    for name, fn in pipelines.items():
        if hasattr(fn, "last_palette"):
            fn.last_palette = None
        t0 = time.perf_counter()
        if getattr(fn, "_accepts_precropped", False):
            produced = fn(cropped_raw, cropped_master, target_size, precropped=True)
        else:
            produced = fn(cropped_raw, cropped_master, target_size)
        out_frames = [_to_rgba_image(f) for f in produced]
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        used_palette = palette if palette is not None else getattr(fn, "last_palette", None)
        metrics = measure_sequence(
            out_frames,
            reference=box_ref,
            palette=used_palette,
            accent_fn=accent_fn,
            key_family=key_family,
            protect_min_px=protect_min_px,
        )
        row = {
            "elapsed_ms": round(elapsed_ms, 2),
            "metrics": metrics,
            "gates": evaluate_gates(metrics, gates),
        }
        if used_palette is not None:
            row["palette"] = list(used_palette)
        results[name] = row
        outputs[name] = out_frames

    return {"results": results, "outputs": outputs}


# ---------------------------------------------------------------- visualization

def _checkerboard(size, tile=10, light=(204, 204, 210, 255), dark=(168, 168, 176, 255)):
    y = np.arange(size)[:, None] // tile
    x = np.arange(size)[None, :] // tile
    grid = np.where(((x + y) & 1)[..., None] == 0, light, dark).astype(np.uint8)
    return Image.fromarray(grid, "RGBA")


def render_contact_sheet(title, rows, frame_indices, dest, *, cell_px=220):
    """Render a nearest-neighbor zoomed RGBA-on-checkerboard comparison contact sheet PNG."""
    items = list(rows.items()) if isinstance(rows, dict) else list(rows)
    if not items:
        raise ValueError("Contact sheet requires at least one row")
    indices = [int(i) for i in frame_indices] or [0]

    label_w = 210
    header_h = 44
    col_h = 22
    pad = 8
    cols = len(indices)
    nrows = len(items)

    width = label_w + cols * (cell_px + pad) + pad
    height = header_h + col_h + nrows * (cell_px + pad) + pad

    canvas = Image.new("RGBA", (width, height), (28, 30, 36, 255))
    draw = ImageDraw.Draw(canvas)
    draw.text((12, 14), str(title), fill=(242, 244, 248, 255))

    for col, idx in enumerate(indices):
        x = label_w + pad + col * (cell_px + pad)
        draw.text((x + 4, header_h + 2), f"f{idx}", fill=(196, 202, 214, 255))

    checker = _checkerboard(cell_px)
    for r, (label, frames) in enumerate(items):
        y = header_h + col_h + pad + r * (cell_px + pad)
        draw.text((12, y + cell_px // 2 - 6), str(label), fill=(230, 234, 242, 255))
        frame_list = list(frames)
        for col, idx in enumerate(indices):
            x = label_w + pad + col * (cell_px + pad)
            tile = checker.copy()
            if 0 <= idx < len(frame_list):
                sprite = _to_rgba_image(frame_list[idx]).resize((cell_px, cell_px), Image.Resampling.NEAREST)
                tile = Image.alpha_composite(tile, sprite)
            canvas.paste(tile, (x, y))

    dest_path = Path(dest)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(dest_path, format="PNG")
    return dest_path
