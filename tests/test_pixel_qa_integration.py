import ast
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

import support  # noqa: F401
from rift_frame.studio import pixel_qa, pixels
from rift_frame.studio.postprocess import engine as pp


def _load_cli_module():
    cli_path = Path(__file__).parents[1] / "examples" / "tools" / "pixel_qa.py"
    spec = importlib.util.spec_from_file_location("pixel_qa_cli", cli_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _color_match_fn(target_rgb, max_delta=8.0):
    target_lab = pp.oklab(np.array([target_rgb], dtype=np.uint8))[0]

    def detect(frame_rgba):
        solid = frame_rgba[..., 3] > 0
        out = np.zeros(solid.shape, dtype=bool)
        if solid.any():
            lab = pp.oklab(frame_rgba[solid, :3])
            out[solid] = pp.delta(lab, target_lab) <= max_delta
        return out

    return detect


def _make_pixel_art_sequence(frame_count=12, logical_size=128, scale=8):
    """Integer-grid 8x upscaled pixel-art clip with hold+flicker, motion, 1px outline, and vivid accent."""
    outline = (20, 18, 30)
    skin = (240, 200, 168)
    hair = (72, 96, 208)
    tunic = (112, 136, 168)
    shade = (80, 100, 132)
    accent = (240, 48, 88)
    palette = [outline, skin, hair, tunic, shade, accent]

    s = logical_size // 64
    frames = []
    for t in range(frame_count):
        grid = np.zeros((logical_size, logical_size, 4), dtype=np.uint8)

        def fill(x0, y0, x1, y1, rgb):
            grid[y0:y1, x0:x1, :3] = rgb
            grid[y0:y1, x0:x1, 3] = 255

        # Outer 1px dark silhouette outline
        bx0, by0, bx1, by1 = 18 * s, 10 * s, 46 * s, 56 * s
        fill(bx0, by0, bx1, by1, outline)
        # Head + hair + tunic interior (inset by exact 1px outline)
        fill(bx0 + 1, by0 + 1, bx1 - 1, 22 * s, hair)
        fill(bx0 + 1, 22 * s, bx1 - 1, 34 * s, skin)
        fill(bx0 + 1, 34 * s, bx1 - 1, by1 - 1, tunic)
        fill(36 * s, 34 * s, bx1 - 1, by1 - 1, shade)
        # Small vivid interior accent (2x2 logical px)
        fill(30 * s, 38 * s, 30 * s + 2, 38 * s + 2, accent)

        # Hold phase (frames 0..7): inject isolated 1-cell 1-frame outline flicker dots
        if t in (1, 3, 5):
            fill(bx0 - 1, 24 * s, bx0, 24 * s + 1, outline)
            fill(bx0 - 1, 36 * s, bx0, 36 * s + 1, outline)
            fill(bx1, 40 * s, bx1 + 1, 40 * s + 1, outline)
            fill(bx1, 48 * s, bx1 + 1, 48 * s + 1, outline)

        # Hold phase (frames 0..7): arm rests; motion phase (frames 8..): arm smoothly extends right
        step = max(0, t - 7)
        y0 = 32 * s
        arm_x1 = bx1 + 4 * s + step
        fill(bx1, y0, arm_x1, y0 + 4 * s, outline)
        fill(bx1, y0 + 1, arm_x1 - 1, y0 + 4 * s - 1, tunic)

        # Exact integer nearest upscale
        upscaled = np.repeat(np.repeat(grid, scale, axis=0), scale, axis=1)
        frames.append(Image.fromarray(upscaled, "RGBA"))

    return frames, palette, accent


def _make_painted_anime_sequence(frame_count=6):
    """512x512 smooth-gradient painted anime character (>500 colors) with a thin 2px glowing accent stripe."""
    accent = (255, 48, 32)
    frames = []
    for t in range(frame_count):
        a = np.zeros((512, 512, 4), dtype=np.uint8)
        shift = t * 4  # smooth 1-cell horizontal motion per frame at 128px

        # Dark outline
        a[48:464, 144 + shift:368 + shift, :3] = (24, 20, 32)
        a[48:464, 144 + shift:368 + shift, 3] = 255

        # Smooth 2D gradient hair (many unique RGBs)
        yy, xx = np.mgrid[0:104, 0:208]
        hair = np.stack([
            np.clip(64 + yy * 0.6 + xx * 0.2, 0, 255),
            np.clip(78 + yy * 0.4 + xx * 0.15, 0, 255),
            np.clip(150 + yy * 0.5 - xx * 0.15, 0, 255),
        ], axis=-1).astype(np.uint8)
        a[56:160, 152 + shift:360 + shift, :3] = hair

        # Smooth 2D gradient skin
        yy, xx = np.mgrid[0:112, 0:208]
        skin = np.stack([
            np.clip(242 - yy * 0.35 - xx * 0.12, 0, 255),
            np.clip(206 - yy * 0.42 - xx * 0.10, 0, 255),
            np.clip(182 - yy * 0.38 - xx * 0.08, 0, 255),
        ], axis=-1).astype(np.uint8)
        a[160:272, 152 + shift:360 + shift, :3] = skin

        # Smooth 2D gradient muted slate outfit
        yy, xx = np.mgrid[0:184, 0:208]
        outfit = np.stack([
            np.clip(92 + yy * 0.25 + xx * 0.12, 0, 255),
            np.clip(90 + yy * 0.20 + xx * 0.10, 0, 255),
            np.clip(104 + yy * 0.22 + xx * 0.08, 0, 255),
        ], axis=-1).astype(np.uint8)
        a[272:456, 152 + shift:360 + shift, :3] = outfit

        # Thin 2px-tall glowing accent trim aligned to top half of 128px cell row (2/4 = 50% cell cover)
        a[320:322, 200 + shift:312 + shift, :3] = accent
        frames.append(Image.fromarray(a, "RGBA"))
    return frames, accent


def _make_spill_frame(include_small_spill=True):
    """128x128 sprite with interior accents, large protected boundary props, and small boundary spill blobs."""
    a = np.zeros((128, 128, 4), dtype=np.uint8)
    # Character body + dark outline
    a[24:104, 36:92] = (24, 24, 32, 255)
    a[26:102, 38:90] = (118, 122, 134, 255)

    # Interior green eyes (two 2x2 patches, completely surrounded by opaque pixels)
    a[42:44, 52:54] = (30, 230, 60, 255)
    a[42:44, 72:74] = (30, 230, 60, 255)

    # Interior magenta gem (3x3 patch, completely interior)
    a[66:69, 62:65] = (240, 40, 230, 255)

    # Large protected boundary-touching green orb (5x5 = 25 px >= 12)
    a[50:55, 92:97] = (35, 225, 55, 255)

    # Large protected boundary-touching magenta prop (4x5 = 20 px >= 12)
    a[74:78, 92:97] = (235, 35, 225, 255)

    if include_small_spill:
        # Small boundary-touching green spill blobs: 3 px + 4 px = 7 px, 2 components
        a[30:33, 35:36] = (40, 215, 50, 255)  # 3 px
        a[80:84, 35:36] = (45, 205, 55, 255)  # 4 px

        # Small boundary-touching magenta spill blobs: 2 px + 5 px = 7 px, 2 components
        a[23:24, 50:52] = (230, 45, 220, 255)  # 2 px
        a[104:105, 60:65] = (225, 40, 215, 255)  # 5 px

    return Image.fromarray(a, "RGBA")


def _make_flicker_and_strand_sequence(frame_count=16):
    """512x512 still body with 1-frame outline flicker dots + a thin 4px strand sweeping smoothly."""
    frames = []
    for t in range(frame_count):
        a = np.zeros((512, 512, 4), dtype=np.uint8)
        # Still body + outline
        a[100:400, 180:300] = (22, 18, 30, 255)
        a[108:392, 188:292] = (120, 110, 160, 255)

        # 1-frame flicker noise pixels on the still left edge at isolated frames
        if t in (3, 6, 9, 12):
            a[160:164, 176:180] = (220, 220, 230, 255)
            a[200:204, 176:180] = (220, 220, 230, 255)
            a[260:264, 176:180] = (220, 220, 230, 255)
            a[320:324, 180:184] = (0, 0, 0, 0)  # 1-frame notch
            a[240:244, 220:224] = (240, 240, 240, 255)  # 1-frame interior flash

        # Moving thin strand (4px tall = 1px at 128px) sliding smoothly down 1 cell every 2 frames
        y = 140 + 4 * (t // 2)
        a[y:y + 4, 300:420] = (22, 18, 30, 255)
        frames.append(Image.fromarray(a, "RGBA"))
    return frames


def _make_hold_motion_pixel_sequence(frame_count=12, logical_size=128, scale=4):
    """Pixel-art clip with realistic sub-pixel hold-phase shade boil (low TV/ΔRGB) + smooth arm motion."""
    outline = (20, 18, 30)
    skin = (240, 200, 168)
    hair = (72, 96, 208)
    tunic_light = (112, 136, 168)
    tunic_mid = (100, 122, 154)
    shade = (80, 100, 132)
    accent = (240, 48, 88)

    s = logical_size // 64
    bx0, by0, bx1, by1 = 18 * s, 10 * s, 46 * s, 56 * s

    def build_frame(t, is_master=False):
        grid = np.zeros((logical_size, logical_size, 4), dtype=np.uint8)

        def fill(x0, y0, x1, y1, rgb):
            grid[y0:y1, x0:x1, :3] = rgb
            grid[y0:y1, x0:x1, 3] = 255

        fill(bx0, by0, bx1, by1, outline)
        fill(bx0 + 1, by0 + 1, bx1 - 1, 22 * s, hair)
        fill(bx0 + 1, 22 * s, bx1 - 1, 34 * s, skin)
        fill(bx0 + 1, 34 * s, 30 * s, by1 - 1, tunic_light)
        fill(30 * s, 34 * s, 38 * s, by1 - 1, tunic_mid)
        fill(38 * s, 34 * s, bx1 - 1, by1 - 1, shade)
        # Small vivid interior accent (2x2 logical px)
        fill(24 * s, 38 * s, 24 * s + 2, 38 * s + 2, accent)

        # Motion phase (frames 8..): arm smoothly extends right
        step = 0 if is_master else max(0, t - 7)
        y0 = 32 * s
        arm_x1 = bx1 + 4 * s + step
        fill(bx1, y0, arm_x1, y0 + 4 * s, outline)
        fill(bx1, y0 + 1, arm_x1 - 1, y0 + 4 * s - 1, tunic_light)

        upscaled = np.repeat(np.repeat(grid, scale, axis=0), scale, axis=1)

        # Hold phase (frames 0..7): 6x6 logical cell patch where sub-pixel voting ratio gently wobbles
        # between 9/16 tunic_light (even) and 7/16 tunic_light (odd) -> low TV (0.125) and low ΔRGB (~1.5),
        # which flips un-locked BOX / mode_vote every frame while temporal_lock locks the hold cleanly.
        if not is_master and t < 8:
            # 4x4 sub-pixel pattern: 9 light / 7 mid on even frames, 7 light / 9 mid on odd frames
            tile = np.empty((scale, scale, 3), dtype=np.uint8)
            tile[:] = tunic_mid
            light_count = 9 if (t % 2 == 0) else 7
            flat = tile.reshape(-1, 3)
            flat[:light_count] = tunic_light
            px0, py0 = 22 * s, 42 * s
            for cy in range(py0, py0 + 6):
                for cx in range(px0, px0 + 6):
                    upscaled[cy * scale:(cy + 1) * scale, cx * scale:(cx + 1) * scale, :3] = tile

        return Image.fromarray(upscaled, "RGBA")

    master = build_frame(0, is_master=True)
    frames = [build_frame(t, is_master=False) for t in range(frame_count)]
    return frames, master, accent


def _make_despill_sequence(spill_family="green", frame_count=4, logical_size=128, scale=4):
    """Sprite sequence with interior green eyes, cyan gem, large >=12px green orb, and small boundary spill."""
    outline = (22, 20, 32)
    armor = (118, 122, 134)
    shadow = (84, 88, 102)
    skin = (236, 198, 168)
    hair = (76, 86, 148)
    green_eye = (30, 225, 65)
    green_orb = (35, 220, 60)
    cyan_gem = (32, 220, 232)
    magenta_gem = (235, 40, 225)
    spill_rgb = (40, 220, 55) if spill_family == "green" else (235, 40, 225)

    def build_grid(include_spill):
        grid = np.zeros((logical_size, logical_size, 4), dtype=np.uint8)

        def fill(x0, y0, x1, y1, rgb):
            grid[y0:y1, x0:x1, :3] = rgb
            grid[y0:y1, x0:x1, 3] = 255

        # Body + 2px dark outline
        fill(36, 24, 92, 104, outline)
        fill(38, 26, 90, 40, hair)
        fill(38, 40, 90, 56, skin)
        fill(38, 56, 90, 102, armor)
        fill(74, 56, 90, 102, shadow)

        # Interior green eyes (two 2x2 patches = 8 px, completely interior)
        fill(52, 44, 54, 46, green_eye)
        fill(72, 44, 74, 46, green_eye)

        # Interior cyan accent gem (3x3 = 9 px)
        fill(62, 64, 65, 67, cyan_gem)

        # Include interior magenta brooch on magenta-spill fixture so magenta is a legitimate palette color
        if spill_family == "magenta":
            fill(62, 78, 65, 81, magenta_gem)

        # Large protected boundary-touching green orb (6x6 = 36 px >= 12 px)
        fill(92, 48, 98, 54, green_orb)

        if include_spill:
            # Small boundary-touching spill blobs: 3 px + 4 px = 7 px, 2 components
            fill(35, 30, 36, 33, spill_rgb)
            fill(35, 80, 36, 84, spill_rgb)

        upscaled = np.repeat(np.repeat(grid, scale, axis=0), scale, axis=1)
        return Image.fromarray(upscaled, "RGBA")

    master = build_grid(include_spill=False)
    frames = [build_grid(include_spill=True) for _ in range(frame_count)]
    regions = {
        "eyes": ((44, 46, 52, 54), (44, 46, 72, 74)),
        "cyan": (64, 67, 62, 65),
        "orb": (48, 54, 92, 98),
        "magenta_brooch": (78, 81, 62, 65),
    }
    colors = {
        "green_eye": green_eye,
        "green_orb": green_orb,
        "cyan_gem": cyan_gem,
        "magenta_gem": magenta_gem,
    }
    return frames, master, regions, colors


def _make_multishade_green_orb_sequence(frame_count=4):
    """512x512 painted warm/neutral character with a 4-shade vivid green orb + eyes (<2% share)."""
    green_shades = [
        (140, 248, 128),  # highlight
        (48, 224, 72),    # bright vivid green
        (32, 168, 52),    # mid green
        (22, 122, 38),    # dark forest green
    ]
    frames = []
    for t in range(frame_count):
        a = np.zeros((512, 512, 4), dtype=np.uint8)
        # Dark outline
        a[48:464, 144:368, :3] = (24, 20, 28)
        a[48:464, 144:368, 3] = 255

        # Rich warm brown gradient hair
        yy, xx = np.mgrid[0:104, 0:208]
        hair = np.stack([
            np.clip(98 + yy * 0.45 + xx * 0.12, 0, 255),
            np.clip(64 + yy * 0.30 + xx * 0.08, 0, 255),
            np.clip(48 + yy * 0.22 + xx * 0.06, 0, 255),
        ], axis=-1).astype(np.uint8)
        a[56:160, 152:360, :3] = hair

        # Smooth peach skin gradient
        yy, xx = np.mgrid[0:112, 0:208]
        skin = np.stack([
            np.clip(242 - yy * 0.32 - xx * 0.10, 0, 255),
            np.clip(204 - yy * 0.38 - xx * 0.09, 0, 255),
            np.clip(178 - yy * 0.34 - xx * 0.08, 0, 255),
        ], axis=-1).astype(np.uint8)
        a[160:272, 152:360, :3] = skin

        # Smooth muted warm charcoal/taupe cloak gradient
        yy, xx = np.mgrid[0:184, 0:208]
        cloak = np.stack([
            np.clip(104 + yy * 0.22 + xx * 0.10, 0, 255),
            np.clip(92 + yy * 0.18 + xx * 0.08, 0, 255),
            np.clip(86 + yy * 0.16 + xx * 0.07, 0, 255),
        ], axis=-1).astype(np.uint8)
        a[272:456, 152:360, :3] = cloak

        # Two crisp bright-green eyes (8x8 src px -> 2x2 at 128px)
        a[192:200, 200:208, :3] = green_shades[1]
        a[192:200, 288:296, :3] = green_shades[1]

        # 4-shade concentric green orb (32x32 src px -> 8x8 at 128px; total green ~1.4% < accent_share)
        # Coordinates at 128px: y in [80, 88), x in [60, 68)
        a[320:352, 240:272, :3] = green_shades[3]  # outer ring: dark green
        a[324:348, 244:268, :3] = green_shades[2]  # mid ring: mid green
        a[328:344, 248:264, :3] = green_shades[1]  # inner ring: bright green
        a[332:340, 252:260, :3] = green_shades[0]  # center: highlight

        frames.append(Image.fromarray(a, "RGBA"))

    # Masks on 128x128 sprite grid
    orb_mask = np.zeros((128, 128), dtype=bool)
    orb_mask[80:88, 60:68] = True
    inner_mask = np.zeros((128, 128), dtype=bool)
    inner_mask[82:86, 62:66] = True
    darker_green_mask = orb_mask & ~inner_mask
    return frames, green_shades, darker_green_mask, inner_mask


def _make_misaligned_grid_sequence(frame_count=4):
    """512x512 pixel-art sprite with dense cell-scale detail and local non-uniform phase warp across halves."""
    outline = (22, 18, 30)
    hair = (72, 92, 178)
    skin = (232, 198, 168)
    band_a = (132, 152, 186)
    band_b = (96, 118, 156)
    band_c = (156, 142, 128)
    band_d = (116, 108, 102)
    frames = []
    # Locally warped X/Y cuts (~4px nominal cell, gently stretched in middle so left & right halves are out of phase)
    x_edges = [128]
    widths = [4] * 24 + [5, 5, 5, 5, 3, 3] + [4] * 34
    for w in widths:
        if x_edges[-1] + w <= 384:
            x_edges.append(x_edges[-1] + w)
    y_edges = [64]
    y_widths = [4] * 40 + [5, 5, 5, 5, 3, 3] + [4] * 44
    for h in y_widths:
        if y_edges[-1] + h <= 448:
            y_edges.append(y_edges[-1] + h)

    for t in range(frame_count):
        a = np.zeros((512, 512, 4), dtype=np.uint8)
        a[y_edges[0]:y_edges[-1], x_edges[0]:x_edges[-1]] = (*outline, 255)
        for yi in range(1, len(y_edges) - 2):
            for xi in range(1, len(x_edges) - 2):
                if yi < 20:
                    palette_pick = hair if (xi % 3 != 0) else band_b
                elif yi < 38:
                    palette_pick = skin
                else:
                    palette_pick = [band_a, band_b, band_c, band_d][(xi + (yi // 2)) % 4]
                a[y_edges[yi]:y_edges[yi + 1], x_edges[xi]:x_edges[xi + 1], :3] = palette_pick
        # Small moving accent band near bottom
        shift = t * 4
        a[400:416, 176 + shift:224 + shift, :3] = (245, 52, 92)
        frames.append(Image.fromarray(a, "RGBA"))
    return frames


class PixelQADependencyTests(unittest.TestCase):
    def test_pixel_qa_has_pure_numpy_and_pillow_dependencies(self):
        source_path = Path(pixel_qa.__file__)
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        allowed = set(sys.stdlib_module_names) | {"numpy", "PIL", "rift_frame"}
        forbidden = {"scipy", "cv2", "skimage", "torch"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    self.assertNotIn(top, forbidden)
                    self.assertIn(top, allowed)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, forbidden)
                    self.assertIn(top, allowed)

    def test_mixel_uneven_run_score_flags_non_integer_nearest_upscale(self):
        # Create a 32x32 striped pixel pattern inside a silhouette
        base = np.zeros((32, 32, 4), dtype=np.uint8)
        for y in range(4, 28):
            for x in range(4, 28):
                base[y, x] = ((200, 120, 80, 255) if (x % 2 == 0) else (80, 110, 190, 255))
        img = Image.fromarray(base, "RGBA")
        integer_2x = img.resize((64, 64), Image.Resampling.NEAREST)
        non_integer_1_5x = img.resize((48, 48), Image.Resampling.NEAREST)

        m_int = pixel_qa.measure_sequence([integer_2x])
        m_mix = pixel_qa.measure_sequence([non_integer_1_5x])
        self.assertEqual(m_int["mixel"]["uneven_run_score"], 0.0)
        self.assertGreater(m_mix["mixel"]["uneven_run_score"], 0.5)


class PixelQAIntegrationTests(unittest.TestCase):
    def test_scenario_1_integer_grid_pixel_art_pipelines(self):
        raw_frames, exact_palette, accent = _make_pixel_art_sequence(frame_count=12, logical_size=128, scale=8)
        master = raw_frames[0]
        accent_fn = _color_match_fn(accent, max_delta=8.0)

        comparison = pixel_qa.compare_pipelines(
            raw_frames,
            master,
            pixel_qa.builtin_pipelines(master, loop=False),
            target_size=128,
            palette=exact_palette,
            accent_fn=accent_fn,
            key_family="none",
            gates="pixel",
        )
        results = comparison["results"]
        expected_keys = {
            "nearest",
            "box",
            "box_stabilize",
            "box_postprocess",
            "box_stabilize_postprocess",
            "post_auto",
        }
        if hasattr(pp, "builtin_profile"):
            expected_keys.update({"post_crisp_pixel", "post_edge_pixel", "post_clean_key"})
        self.assertEqual(set(results.keys()), expected_keys)

        for name, row in results.items():
            with self.subTest(pipeline=name):
                m = row["metrics"]
                self.assertEqual(m["color"]["off_palette_px"], 0)
                self.assertEqual(m["silhouette"]["semi_transparent_px"], 0)
                self.assertGreaterEqual(m["color"]["min_accent_px"], 1)
                self.assertGreater(m["color"]["outline_dark_ratio"], 0.85)
                self.assertTrue(row["gates"]["passed"], row["gates"]["failures"])

        # Stabilization + postprocess lowers quiet-third jitter and 1-frame flicker vs unstabilized box/postprocess.
        box_m = results["box"]["metrics"]["temporal"]
        bp_m = results["box_postprocess"]["metrics"]["temporal"]
        bsp_m = results["box_stabilize_postprocess"]["metrics"]["temporal"]
        self.assertGreater(box_m["one_frame_flicker_px"], 0)
        self.assertGreater(bp_m["quiet_third_changed_px"], 0)
        self.assertLess(bsp_m["one_frame_flicker_px"], bp_m["one_frame_flicker_px"])
        self.assertLess(bsp_m["quiet_third_changed_px"], bp_m["quiet_third_changed_px"])
        self.assertEqual(bsp_m["one_frame_flicker_px"], 0)

    def test_scenario_2_painted_smooth_gradient_anime_accent_protect(self):
        raw_frames, accent = _make_painted_anime_sequence(frame_count=6)
        master = raw_frames[0]

        # Confirm fixture genuinely has >500 unique colors
        raw_metrics = pixel_qa.measure_sequence([master])
        self.assertGreater(raw_metrics["color"]["unique_colors"], 500)

        accent_fn = _color_match_fn(accent, max_delta=8.0)
        pipes = pixel_qa.builtin_pipelines(master, loop=False)
        selected = {"box": pipes["box"], "box_postprocess": pipes["box_postprocess"]}

        comparison = pixel_qa.compare_pipelines(
            raw_frames,
            master,
            selected,
            target_size=128,
            accent_fn=accent_fn,
            key_family="none",
            gates="anime",
        )
        box_row = comparison["results"]["box"]
        post_row = comparison["results"]["box_postprocess"]

        # Raw BOX averages the thin glowing stripe with the muted outfit, washing out vivid accent pixels.
        # Postprocess restores the accent via accent_protect while keeping exact palette compliance and high IoU.
        self.assertGreater(
            post_row["metrics"]["color"]["mean_accent_px"],
            box_row["metrics"]["color"]["mean_accent_px"] + 5,
        )
        self.assertGreaterEqual(post_row["metrics"]["color"]["min_accent_px"], 10)
        self.assertEqual(post_row["metrics"]["color"]["off_palette_px"], 0)
        self.assertGreaterEqual(post_row["metrics"]["silhouette"]["min_alpha_iou"], 0.99)
        self.assertTrue(post_row["gates"]["passed"], post_row["gates"]["failures"])

    def test_scenario_3_green_and_magenta_boundary_spill_with_protection(self):
        dirty_frames = [_make_spill_frame(include_small_spill=True) for _ in range(2)]
        clean_frames = [_make_spill_frame(include_small_spill=False) for _ in range(2)]

        # Dirty: ONLY the small boundary blobs (7px, 2 components per frame) are flagged;
        # interior green eyes, interior magenta gem, and large >=12px boundary props are protected.
        m_green = pixel_qa.measure_sequence(dirty_frames, key_family="green")
        self.assertEqual(m_green["spill"]["boundary_green_spill_px"], 14)
        self.assertEqual(m_green["spill"]["boundary_green_components"], 4)
        self.assertEqual(m_green["spill"]["boundary_magenta_spill_px"], 14)
        self.assertEqual(m_green["spill"]["boundary_magenta_components"], 4)
        self.assertEqual(m_green["spill"]["active_boundary_spill_px"], 14)

        g_green = pixel_qa.evaluate_gates(m_green)
        self.assertFalse(g_green["passed"])
        self.assertTrue(any("max_boundary_spill_px" in f for f in g_green["failures"]))

        m_magenta = pixel_qa.measure_sequence(dirty_frames, key_family="magenta")
        self.assertEqual(m_magenta["spill"]["active_boundary_spill_px"], 14)
        self.assertFalse(pixel_qa.evaluate_gates(m_magenta)["passed"])

        m_none = pixel_qa.measure_sequence(dirty_frames, key_family="none")
        self.assertEqual(m_none["spill"]["active_boundary_spill_px"], 0)
        self.assertTrue(pixel_qa.evaluate_gates(m_none)["passed"])

        # Clean: large boundary green/magenta props and interior features remain -> 0 spill!
        m_clean = pixel_qa.measure_sequence(clean_frames, key_family=None)
        self.assertEqual(m_clean["spill"]["boundary_green_spill_px"], 0)
        self.assertEqual(m_clean["spill"]["boundary_green_components"], 0)
        self.assertEqual(m_clean["spill"]["boundary_magenta_spill_px"], 0)
        self.assertEqual(m_clean["spill"]["boundary_magenta_components"], 0)
        self.assertTrue(pixel_qa.evaluate_gates(m_clean)["passed"])

    def test_scenario_4_still_hold_flicker_and_moving_thin_strand(self):
        raw_frames = _make_flicker_and_strand_sequence(frame_count=16)
        master = raw_frames[0]

        def strand_region_mask(frame_rgba):
            mask = np.zeros(frame_rgba.shape[:2], dtype=bool)
            # Strand lives in columns 75..105 (300..420 / 4) on 128px grid
            mask[:, 76:104] = frame_rgba[:, 76:104, 3] > 0
            return mask

        pipes = pixel_qa.builtin_pipelines(master, loop=False)
        comparison = pixel_qa.compare_pipelines(
            raw_frames,
            master,
            {"box": pipes["box"], "box_stabilize": pipes["box_stabilize"]},
            target_size=128,
            accent_fn=strand_region_mask,
            key_family="none",
        )
        box_m = comparison["results"]["box"]["metrics"]
        stab_m = comparison["results"]["box_stabilize"]["metrics"]

        # 1-frame flicker drops sharply after stabilize
        self.assertGreater(box_m["temporal"]["one_frame_flicker_px"], 0)
        self.assertLess(stab_m["temporal"]["one_frame_flicker_px"], box_m["temporal"]["one_frame_flicker_px"])
        self.assertEqual(stab_m["temporal"]["one_frame_flicker_px"], 0)

        # Moving thin strand remains present across every frame
        self.assertGreaterEqual(stab_m["color"]["min_accent_px"], 20)
        self.assertAlmostEqual(
            stab_m["color"]["mean_accent_px"],
            box_m["color"]["mean_accent_px"],
            delta=2.0,
        )

    def test_scenario_5_end_to_end_pixels_process_postprocess_qa_and_sheet(self):
        raw_frames, _, accent = _make_pixel_art_sequence(frame_count=8, logical_size=64, scale=8)
        accent_fn = _color_match_fn(accent, max_delta=8.0)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "raw"
            src_dir.mkdir()
            src_paths = []
            for i, img in enumerate(raw_frames):
                p = src_dir / f"{i:04d}.png"
                img.save(p)
                src_paths.append(p)

            source = pixels.ingest(
                root,
                root / "assets" / "src",
                src_paths,
                label="Idle",
                direction="S",
                mode="rgba",
            )
            options = {
                "sizes": [128],
                "edge_finish": True,
                "stabilize": True,
                "loop": False,
            }
            render = pixels.process(root, root / "runs" / "r1", source, options)
            variant = render["variants"][0]
            processed = [Image.open(root / row["path"]).convert("RGBA") for row in variant["frames"]]

            # Postprocess with accent protection against original frames
            profile = pp.auto_profile()
            state = pp.extract([raw_frames[0]], profile, sprites=processed)
            mapper = pp.Mapper(profile, state)
            crop = (0, 0, raw_frames[0].width, raw_frames[0].height)
            post_frames = [
                Image.fromarray(mapper.apply(spr, source=orig, crop=crop)[0], "RGBA")
                for spr, orig in zip(processed, raw_frames)
            ]

            metrics = pixel_qa.measure_sequence(
                post_frames,
                raw_frames=raw_frames,
                crop=crop,
                palette=mapper.used,
                accent_fn=accent_fn,
                key_family="none",
            )
            gate_result = pixel_qa.evaluate_gates(metrics, "pixel")
            self.assertTrue(gate_result["passed"], gate_result["failures"])
            self.assertEqual(metrics["color"]["off_palette_px"], 0)
            self.assertEqual(metrics["silhouette"]["semi_transparent_px"], 0)

            report_path = root / "qa-report.json"
            report_path.write_text(
                json.dumps({"metrics": metrics, "gates": gate_result}, indent=2),
                encoding="utf-8",
            )
            loaded = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertTrue(loaded["gates"]["passed"])

            sheet_path = pixel_qa.render_contact_sheet(
                "E2E Pixel QA",
                {"pixels+stabilize": processed, "postprocess": post_frames},
                [0, 2, 5, 7],
                root / "sheet.png",
                cell_px=128,
            )
            self.assertTrue(sheet_path.is_file())
            with Image.open(sheet_path) as sheet:
                self.assertEqual(sheet.format, "PNG")
                self.assertGreater(sheet.width, 4 * 128)
                self.assertGreater(sheet.height, 2 * 128)

    def test_scenario_6_cli_smoke_test(self):
        cli = _load_cli_module()
        raw_frames, _, _ = _make_pixel_art_sequence(frame_count=8, logical_size=64, scale=8)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames_dir = root / "frames"
            frames_dir.mkdir()
            for i, img in enumerate(raw_frames):
                img.save(frames_dir / f"frame_{i:03d}.png")
            master_path = root / "master.png"
            raw_frames[0].save(master_path)

            out_ok = root / "out_ok"
            code = cli.main([
                "--frames", str(frames_dir),
                "--master", str(master_path),
                "--output", str(out_ok),
                "--size", "64",
                "--limit", "6",
                "--pipelines", "nearest,box,box_postprocess",
                "--gate-preset", "pixel",
                "--key-family", "none",
                "--fail-on-gate",
            ])
            self.assertEqual(code, 0)
            report_file = out_ok / "qa-report.json"
            sheet_file = out_ok / "compare.png"
            self.assertTrue(report_file.is_file())
            self.assertTrue(sheet_file.is_file())

            report = json.loads(report_file.read_text(encoding="utf-8"))
            self.assertEqual(report["target_size"], 64)
            self.assertEqual(len(report["frame_files"]), 6)
            self.assertEqual(set(report["results"].keys()), {"nearest", "box", "box_postprocess"})
            for row in report["results"].values():
                self.assertTrue(row["gates"]["passed"], row["gates"]["failures"])

            with Image.open(sheet_file) as sheet:
                self.assertEqual(sheet.format, "PNG")
                self.assertGreater(sheet.width, 0)
                self.assertGreater(sheet.height, 0)

            # Verify --fail-on-gate exits non-zero when boundary green spill violates strict gate
            spill_dir = root / "spill_frames"
            spill_dir.mkdir()
            for i in range(3):
                _make_spill_frame(include_small_spill=True).save(spill_dir / f"f_{i:02d}.png")
            out_fail = root / "out_fail"
            fail_code = cli.main([
                "--frames", str(spill_dir),
                "--output", str(out_fail),
                "--size", "128",
                "--pipelines", "box",
                "--gate-preset", "strict",
                "--key-family", "green",
                "--fail-on-gate",
            ])
            self.assertEqual(fail_code, 1)
            fail_report = json.loads((out_fail / "qa-report.json").read_text(encoding="utf-8"))
            self.assertFalse(fail_report["results"]["box"]["gates"]["passed"])

            # Verify CLI default pipelines and 'all' expansion include the new built-in presets
            self.assertEqual(
                cli._parse_pipelines(None),
                ["box", "box_stabilize", "box_postprocess", "post_crisp_pixel", "post_edge_pixel", "post_clean_key"],
            )
            self.assertEqual(cli._parse_pipelines(["all"]), list(cli.ALL_PIPELINES))

            if hasattr(pp, "builtin_profile"):
                out_presets = root / "out_presets"
                preset_code = cli.main([
                    "--frames", str(frames_dir),
                    "--master", str(master_path),
                    "--output", str(out_presets),
                    "--size", "64",
                    "--limit", "4",
                    "--pipelines", "box,post_crisp_pixel,post_edge_pixel,post_clean_key",
                    "--gate-preset", "pixel",
                    "--key-family", "none",
                    "--fail-on-gate",
                ])
                self.assertEqual(preset_code, 0)
                preset_report = json.loads((out_presets / "qa-report.json").read_text(encoding="utf-8"))
                self.assertEqual(
                    set(preset_report["results"].keys()),
                    {"box", "post_crisp_pixel", "post_edge_pixel", "post_clean_key"},
                )

    def test_scenario_7_builtin_presets_matrix_hold_and_motion(self):
        raw_frames, master, accent = _make_hold_motion_pixel_sequence(frame_count=12, logical_size=128, scale=4)
        accent_fn = _color_match_fn(accent, max_delta=8.0)

        pipes = pixel_qa.builtin_pipelines(master, loop=False)
        selected = {
            "box": pipes["box"],
            "box_postprocess": pipes["box_postprocess"],
            "post_crisp_pixel": pipes["post_crisp_pixel"],
            "post_edge_pixel": pipes["post_edge_pixel"],
            "post_clean_key": pipes["post_clean_key"],
        }
        comparison = pixel_qa.compare_pipelines(
            raw_frames,
            master,
            selected,
            target_size=128,
            accent_fn=accent_fn,
            key_family="none",
            gates="pixel",
        )
        results = comparison["results"]

        for name in ("box_postprocess", "post_crisp_pixel", "post_edge_pixel", "post_clean_key"):
            with self.subTest(preset=name):
                row = results[name]
                m = row["metrics"]
                self.assertTrue(row["gates"]["passed"], row["gates"]["failures"])
                self.assertEqual(m["color"]["off_palette_px"], 0)
                self.assertEqual(m["silhouette"]["semi_transparent_px"], 0)
                self.assertGreaterEqual(m["color"]["min_accent_px"], 1)
                self.assertGreater(m["color"]["outline_dark_ratio"], 0.85)
                self.assertGreater(m["temporal"]["max_changed_px"], 0)

        box_tmp = results["box"]["metrics"]["temporal"]
        self.assertGreater(box_tmp["quiet_third_changed_px"], 0)
        self.assertGreater(box_tmp["one_frame_flicker_per_frame"], 0)

        for name in ("post_crisp_pixel", "post_clean_key"):
            with self.subTest(temporal_lock_preset=name):
                tmp = results[name]["metrics"]["temporal"]
                self.assertLess(tmp["quiet_third_changed_px"], box_tmp["quiet_third_changed_px"])
                self.assertLess(tmp["one_frame_flicker_per_frame"], box_tmp["one_frame_flicker_per_frame"])

    def test_scenario_8_chroma_spill_cleanup_green_and_magenta_with_protection(self):
        for family in ("green", "magenta"):
            with self.subTest(spill_family=family):
                raw_frames, master, regions, colors = _make_despill_sequence(
                    spill_family=family,
                    frame_count=4,
                    logical_size=128,
                    scale=4,
                )
                other_family = "magenta" if family == "green" else "green"
                spill_field = f"boundary_{family}_spill_px"

                pipes = {
                    "box": pixel_qa.builtin_pipelines(master)["box"],
                    "clean_auto": pixel_qa.preset_pipeline(master, "clean-key", overrides={"mapping": {"despill": "auto"}}),
                    "clean_targeted": pixel_qa.preset_pipeline(master, "clean-key", overrides={"mapping": {"despill": family}}),
                    "clean_wrong_dir": pixel_qa.preset_pipeline(master, "clean-key", overrides={"mapping": {"despill": other_family}}),
                    "clean_cap_10": pixel_qa.preset_pipeline(
                        master,
                        "clean-key",
                        overrides={"mapping": {"despill": family, "despill_max_px": 10}},
                    ),
                    "clean_cap_2": pixel_qa.preset_pipeline(
                        master,
                        "clean-key",
                        overrides={"mapping": {"despill": family, "despill_max_px": 2}},
                    ),
                }
                comparison = pixel_qa.compare_pipelines(
                    raw_frames,
                    master,
                    pipes,
                    target_size=128,
                    key_family=family,
                    gates="pixel",
                )
                results = comparison["results"]
                outputs = comparison["outputs"]

                # Raw box retains small boundary spill (7 px/frame * 4 frames = 28 px)
                self.assertEqual(results["box"]["metrics"]["spill"][spill_field], 28)

                # Wrong key direction and too-small despill_max_px=2 do not remove the 3px & 4px blobs
                self.assertGreater(results["clean_wrong_dir"]["metrics"]["spill"][spill_field], 0)
                self.assertGreater(results["clean_cap_2"]["metrics"]["spill"][spill_field], 0)

                eye_match = _color_match_fn(colors["green_eye"], max_delta=12.0)
                cyan_match = _color_match_fn(colors["cyan_gem"], max_delta=12.0)
                orb_match = _color_match_fn(colors["green_orb"], max_delta=12.0)
                mag_match = _color_match_fn(colors["magenta_gem"], max_delta=12.0)

                for name in ("clean_auto", "clean_targeted", "clean_cap_10"):
                    with self.subTest(pipeline=name):
                        row = results[name]
                        m = row["metrics"]
                        self.assertEqual(m["spill"][spill_field], 0)
                        self.assertEqual(m["spill"]["active_boundary_spill_px"], 0)
                        self.assertEqual(m["color"]["off_palette_px"], 0)
                        self.assertEqual(m["silhouette"]["semi_transparent_px"], 0)
                        self.assertTrue(row["gates"]["passed"], row["gates"]["failures"])

                        # Protected features must remain intact on every output frame
                        for frame in outputs[name]:
                            arr = np.asarray(frame.convert("RGBA"))
                            eye_count = 0
                            for y0, y1, x0, x1 in regions["eyes"]:
                                eye_count += int(eye_match(arr)[y0:y1, x0:x1].sum())
                            self.assertGreaterEqual(eye_count, 6)

                            cy0, cy1, cx0, cx1 = regions["cyan"]
                            self.assertGreaterEqual(int(cyan_match(arr)[cy0:cy1, cx0:cx1].sum()), 7)

                            oy0, oy1, ox0, ox1 = regions["orb"]
                            self.assertGreaterEqual(int(orb_match(arr)[oy0:oy1, ox0:ox1].sum()), 30)

                            if family == "magenta":
                                my0, my1, mx0, mx1 = regions["magenta_brooch"]
                                self.assertGreaterEqual(int(mag_match(arr)[my0:my1, mx0:mx1].sum()), 7)

    def test_scenario_9_multishade_vivid_accent_preservation(self):
        raw_frames, green_shades, darker_green_mask, inner_mask = _make_multishade_green_orb_sequence(frame_count=4)
        master = raw_frames[0]

        comparison = pixel_qa.compare_pipelines(
            raw_frames,
            master,
            {"auto": pixel_qa.preset_pipeline(master, "auto")},
            target_size=128,
            key_family="none",
            gates="anime",
        )
        row = comparison["results"]["auto"]
        self.assertTrue(row["gates"]["passed"], row["gates"]["failures"])
        self.assertEqual(row["metrics"]["color"]["off_palette_px"], 0)
        self.assertEqual(row["metrics"]["silhouette"]["semi_transparent_px"], 0)

        for frame in comparison["outputs"]["auto"]:
            arr = np.asarray(frame.convert("RGBA"))
            # Darker green rings must remain genuinely green (NOT blocked into muddy brown/gray by accent_radius)
            dark_rgb = arr[darker_green_mask, :3].astype(np.int16)
            dark_lab = pp.oklab(dark_rgb)
            dark_chroma = np.hypot(dark_lab[:, 1], dark_lab[:, 2])
            is_vivid_green = (
                (dark_rgb[:, 1] - np.maximum(dark_rgb[:, 0], dark_rgb[:, 2]) >= 20)
                & (dark_lab[:, 1] < -0.04)
                & (dark_chroma >= 0.06)
            )
            self.assertGreaterEqual(
                float(is_vivid_green.mean()),
                0.90,
                f"Darker green shades were blocked into non-green colors: mean vivid green ratio={is_vivid_green.mean():.3f}",
            )

            # Inner bright green core must also stay vivid green
            inner_rgb = arr[inner_mask, :3].astype(np.int16)
            inner_green = (inner_rgb[:, 1] - np.maximum(inner_rgb[:, 0], inner_rgb[:, 2])) >= 25
            self.assertGreaterEqual(float(inner_green.mean()), 0.90)

    def test_scenario_10_per_preset_parameter_customization_and_overrides(self):
        # 1) crisp-pixel: temporal_lock=False vs True
        hm_frames, hm_master, hm_accent = _make_hold_motion_pixel_sequence(frame_count=12, logical_size=128, scale=4)
        crisp_locked = pixel_qa.preset_pipeline(hm_master, "crisp-pixel", overrides={"mapping": {"temporal_lock": True}})
        crisp_unlocked = pixel_qa.preset_pipeline(hm_master, "crisp-pixel", overrides={"mapping": {"temporal_lock": False}})
        self.assertTrue(crisp_locked.profile["mapping"]["temporal_lock"])
        self.assertFalse(crisp_unlocked.profile["mapping"]["temporal_lock"])

        hm_cmp = pixel_qa.compare_pipelines(
            hm_frames,
            hm_master,
            {"crisp_locked": crisp_locked, "crisp_unlocked": crisp_unlocked},
            target_size=128,
            accent_fn=_color_match_fn(hm_accent, max_delta=8.0),
            key_family="none",
            gates="pixel",
        )
        locked_out = [np.asarray(f) for f in hm_cmp["outputs"]["crisp_locked"]]
        unlocked_out = [np.asarray(f) for f in hm_cmp["outputs"]["crisp_unlocked"]]
        self.assertTrue(any(not np.array_equal(a, b) for a, b in zip(locked_out, unlocked_out)))
        self.assertLess(
            hm_cmp["results"]["crisp_locked"]["metrics"]["temporal"]["quiet_third_changed_px"],
            hm_cmp["results"]["crisp_unlocked"]["metrics"]["temporal"]["quiet_third_changed_px"],
        )
        self.assertLess(
            hm_cmp["results"]["crisp_locked"]["metrics"]["temporal"]["one_frame_flicker_per_frame"],
            hm_cmp["results"]["crisp_unlocked"]["metrics"]["temporal"]["one_frame_flicker_per_frame"],
        )
        for key in ("crisp_locked", "crisp_unlocked"):
            self.assertTrue(hm_cmp["results"][key]["gates"]["passed"], hm_cmp["results"][key]["gates"]["failures"])
            self.assertEqual(hm_cmp["results"][key]["metrics"]["color"]["off_palette_px"], 0)

        # 2) edge-pixel: edge_snap_warp=False vs True
        mis_frames = _make_misaligned_grid_sequence(frame_count=4)
        mis_master = mis_frames[0]
        edge_no_warp = pixel_qa.preset_pipeline(mis_master, "edge-pixel", overrides={"mapping": {"edge_snap_warp": False}})
        edge_warp = pixel_qa.preset_pipeline(mis_master, "edge-pixel", overrides={"mapping": {"edge_snap_warp": True}})
        self.assertFalse(edge_no_warp.profile["mapping"]["edge_snap_warp"])
        self.assertTrue(edge_warp.profile["mapping"]["edge_snap_warp"])

        edge_cmp = pixel_qa.compare_pipelines(
            mis_frames,
            mis_master,
            {"edge_no_warp": edge_no_warp, "edge_warp": edge_warp},
            target_size=128,
            key_family="none",
            gates="anime",
        )
        nw_out = [np.asarray(f) for f in edge_cmp["outputs"]["edge_no_warp"]]
        w_out = [np.asarray(f) for f in edge_cmp["outputs"]["edge_warp"]]
        self.assertTrue(
            any(not np.array_equal(a, b) for a, b in zip(nw_out, w_out)),
            "edge_snap_warp=True vs False should measurably change output on misaligned grid fixture",
        )
        for key in ("edge_no_warp", "edge_warp"):
            row = edge_cmp["results"][key]
            self.assertTrue(row["gates"]["passed"], row["gates"]["failures"])
            self.assertEqual(row["metrics"]["color"]["off_palette_px"], 0)
            self.assertEqual(row["metrics"]["silhouette"]["semi_transparent_px"], 0)

        # 3) clean-key: despill="off" vs "magenta" and custom despill_max_px
        mag_frames, mag_master, _, _ = _make_despill_sequence(spill_family="magenta", frame_count=4)
        ck_off = pixel_qa.preset_pipeline(mag_master, "clean-key", overrides={"mapping": {"despill": "off"}})
        ck_mag_small = pixel_qa.preset_pipeline(
            mag_master,
            "clean-key",
            overrides={"mapping": {"despill": "magenta", "despill_max_px": 2}},
        )
        ck_mag_clean = pixel_qa.preset_pipeline(
            mag_master,
            "clean-key",
            overrides={"mapping": {"despill": "magenta", "despill_max_px": 10}},
        )
        self.assertEqual(ck_off.profile["mapping"]["despill"], "off")
        self.assertEqual(ck_mag_clean.profile["mapping"]["despill"], "magenta")
        self.assertEqual(ck_mag_clean.profile["mapping"]["despill_max_px"], 10)

        ck_cmp = pixel_qa.compare_pipelines(
            mag_frames,
            mag_master,
            {"ck_off": ck_off, "ck_mag_small": ck_mag_small, "ck_mag_clean": ck_mag_clean},
            target_size=128,
            key_family="magenta",
            gates="pixel",
        )
        self.assertGreater(ck_cmp["results"]["ck_off"]["metrics"]["spill"]["boundary_magenta_spill_px"], 0)
        self.assertGreater(ck_cmp["results"]["ck_mag_small"]["metrics"]["spill"]["boundary_magenta_spill_px"], 0)
        self.assertEqual(ck_cmp["results"]["ck_mag_clean"]["metrics"]["spill"]["boundary_magenta_spill_px"], 0)
        self.assertTrue(ck_cmp["results"]["ck_mag_clean"]["gates"]["passed"], ck_cmp["results"]["ck_mag_clean"]["gates"]["failures"])
        off_out = [np.asarray(f) for f in ck_cmp["outputs"]["ck_off"]]
        clean_out = [np.asarray(f) for f in ck_cmp["outputs"]["ck_mag_clean"]]
        self.assertTrue(any(not np.array_equal(a, b) for a, b in zip(off_out, clean_out)))

        # 4) Invalid base or override raises ValueError
        with self.assertRaises(ValueError):
            pixel_qa.preset_pipeline(hm_master, "auto", base="invalid_base")
        with self.assertRaises(ValueError):
            pixel_qa.preset_pipeline(hm_master, "clean-key", overrides={"mapping": {"despill_max_px": 999}})

    def test_chroma_mask_calibration_and_non_square_crop_regression(self):
        # 1) Dark muted purple armor outlines are NOT flagged as magenta spill;
        #    bright & pale vivid magenta spill IS flagged; bright teal/cyan is NOT flagged as green spill.
        frame = np.zeros((64, 64, 4), dtype=np.uint8)
        # Neutral interior body
        frame[16:48, 16:48] = (120, 124, 134, 255)
        # Dark muted purple outline blobs along boundary (3px each)
        frame[20:23, 15:16] = (65, 40, 78, 255)
        frame[26:29, 15:16] = (60, 40, 75, 255)
        frame[32:35, 15:16] = (75, 45, 85, 255)
        # Bright teal/cyan boundary accent (3px) - must NOT count as green spill
        frame[38:41, 15:16] = (20, 200, 165, 255)

        m_clean = pixel_qa.measure_sequence([Image.fromarray(frame, "RGBA")], key_family=None)
        self.assertEqual(m_clean["spill"]["boundary_magenta_spill_px"], 0)
        self.assertEqual(m_clean["spill"]["boundary_green_spill_px"], 0)
        self.assertEqual(m_clean["spill"]["active_boundary_spill_px"], 0)

        # Add bright magenta spill (3px) + pale near-white magenta spill (2px) on boundary
        dirty = frame.copy()
        dirty[20:23, 48:49] = (230, 35, 220, 255)
        dirty[30:32, 48:49] = (255, 215, 255, 255)
        m_dirty = pixel_qa.measure_sequence([Image.fromarray(dirty, "RGBA")], key_family="magenta")
        self.assertEqual(m_dirty["spill"]["boundary_magenta_spill_px"], 5)
        self.assertEqual(m_dirty["spill"]["boundary_magenta_components"], 2)
        self.assertEqual(m_dirty["spill"]["active_boundary_spill_px"], 5)

        # 2) Clean 1x pixel art with 1px outline next to 2px shading block is not penalized by uneven_run_score
        art = np.zeros((32, 32, 4), dtype=np.uint8)
        art[4:28, 6:26] = (20, 18, 30, 255)
        art[5:27, 7:25] = (112, 136, 168, 255)
        art[5:27, 7:9] = (140, 164, 196, 255)
        art[5:27, 23:25] = (80, 100, 132, 255)
        m_art = pixel_qa.measure_sequence([Image.fromarray(art, "RGBA")])
        self.assertEqual(m_art["mixel"]["uneven_run_score"], 0.0)

        # 3) Non-square custom crop in compare_pipelines aligns box_ref, base pipelines, and postprocess
        raw_frames = []
        for t in range(3):
            canvas = np.zeros((256, 384, 4), dtype=np.uint8)
            # Non-square sprite inside custom crop (48, 16, 336, 208) -> 288x192 (3:2)
            # Place visible asymmetric details near the left/right edges of the crop so a second
            # square center-crop would chop them off and wreck Alpha IoU.
            dx = t * 4
            canvas[48:176, 64 + dx:316 + dx] = (22, 20, 32, 255)
            canvas[56:168, 72 + dx:308 + dx] = (118, 138, 174, 255)
            canvas[64:160, 80 + dx:112 + dx] = (232, 196, 164, 255)
            canvas[64:160, 268 + dx:300 + dx] = (240, 56, 88, 255)
            raw_frames.append(Image.fromarray(canvas, "RGBA"))

        crop_box = (48, 16, 336, 208)  # 288x192 non-square crop
        pipes = pixel_qa.builtin_pipelines(raw_frames[0], loop=False)
        selected = {
            "box": pipes["box"],
            "box_stabilize": pipes["box_stabilize"],
            "box_postprocess": pipes["box_postprocess"],
            "post_crisp_pixel": pipes["post_crisp_pixel"],
        }
        cmp_res = pixel_qa.compare_pipelines(
            raw_frames,
            raw_frames[0],
            selected,
            target_size=64,
            crop=crop_box,
            key_family="none",
            gates="pixel",
        )
        box_m = cmp_res["results"]["box"]["metrics"]
        self.assertEqual(box_m["silhouette"]["min_alpha_iou"], 1.0)
        self.assertEqual(box_m["color"]["mean_oklab_err"], 0.0)
        for name in ("box", "box_stabilize", "box_postprocess", "post_crisp_pixel"):
            with self.subTest(non_square_pipeline=name):
                row = cmp_res["results"][name]
                self.assertGreaterEqual(row["metrics"]["silhouette"]["min_alpha_iou"], 0.98)
                self.assertEqual(row["metrics"]["silhouette"]["semi_transparent_px"], 0)
                if name in ("box_postprocess", "post_crisp_pixel"):
                    self.assertEqual(row["metrics"]["color"]["off_palette_px"], 0)
                self.assertTrue(row["gates"]["passed"], row["gates"]["failures"])


if __name__ == "__main__":
    unittest.main()
