import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

import support  # noqa: F401
from rift_frame import cli, core
from rift_frame.studio import pixels, postprocess, project, shares
from rift_frame.studio.postprocess import cli as post_cli, engine as pp, project as post
from rift_frame.studio.worker import Studio

SKIN, SHADOW, HAIR, OUTLINE = (240, 200, 170), (200, 150, 120), (90, 110, 220), (20, 18, 30)
LIP, GREY = (220, 60, 70), (172, 168, 176)


def character(size=256, lip=True, offset=0):
    """A test figure: outline, shaded skin, hair and cloth ramps, and a small red mouth."""
    a = np.zeros((size, size, 4), np.uint8)
    s = size / 256

    def box(x0, y0, x1, y1, c, ramp=0):
        rows = slice(int(y0 * s), int(y1 * s))
        cols = slice(int(x0 * s) + offset, int(x1 * s) + offset)
        h = rows.stop - rows.start
        # Painted sprites shade every area; a flat figure would give each colour its own palette slot.
        shade = np.linspace(0, ramp, h)[:, None, None] if h > 0 else 0
        a[rows, cols, :3] = np.clip(np.array(c) - shade, 0, 255)
        a[rows, cols, 3] = 255

    box(60, 20, 196, 240, OUTLINE)
    box(64, 24, 192, 150, SKIN, 70)
    box(64, 150, 192, 236, (90, 160, 90), 80)
    box(64, 24, 192, 70, HAIR, 90)
    if lip:
        box(120, 110, 132, 116, LIP)
    return a


def lab(c):
    return pp.oklab(np.array([c]))[0]


def close(colors, target, limit=6):
    return any(pp.delta(lab(pp.parse_hex(c)), lab(target)) < limit for c in colors)


class AlgorithmTests(unittest.TestCase):
    def test_extraction_is_deterministic_and_keeps_a_small_saturated_accent(self):
        frames = [character(), character(offset=4)]
        first, second = pp.extract(frames, pp.auto_profile()), pp.extract(frames, pp.auto_profile())
        self.assertEqual(first, second)
        palette = [c["rgb"] for c in first["colors"]]
        self.assertTrue(close(palette, LIP), palette)
        self.assertTrue(any(a["kept"] and close([a["rgb"]], LIP) for a in first["accents"]))

    def test_low_chroma_and_matte_fringe_colours_are_not_accents(self):
        frame = character()
        frame[120:126, 150:160, :3] = GREY  # a dull patch inside the figure
        frame[20:236, 60:62, :3] = (250, 120, 240)  # a magenta fringe along the silhouette only
        found = pp.extract([frame], pp.auto_profile())["accents"]
        self.assertFalse(any(close([a["rgb"]], GREY, 4) for a in found), found)
        self.assertFalse(any(close([a["rgb"]], (250, 120, 240), 8) for a in found), found)

    def test_locked_colours_survive_any_count_and_excluded_accents_are_dropped(self):
        for count in (4, 8, 24):
            profile = pp.normalize({"palette": {"count": count, "colors": [{"rgb": "#00ff00", "locked": True}],
                                                "exclude": []}})
            colors = [c["rgb"] for c in pp.extract([character()], profile)["colors"]]
            self.assertIn("#00ff00", colors)
        many = [{"rgb": "#%02x%02x40" % (i * 20, 255 - i * 20), "locked": True} for i in range(10)]
        colors = [c["rgb"] for c in pp.extract([character()], pp.normalize({"palette": {"count": 4, "colors": many}}))["colors"]]
        self.assertTrue({c["rgb"] for c in many} <= set(colors))  # locking more colours than the count keeps them all
        lip = next(a["rgb"] for a in pp.extract([character()], pp.auto_profile())["accents"] if close([a["rgb"]], LIP))
        profile = pp.normalize({"palette": {"exclude": [lip]}})
        state = pp.extract([character()], profile)
        self.assertFalse(any(a["rgb"] == lip for a in state["accents"]))

    def test_output_uses_only_palette_colours_and_keeps_alpha(self):
        frame = character()
        frame[100:140, 100:140, :3] = np.random.default_rng(3).integers(0, 255, (40, 40, 3))
        frame[0:10, 0:10] = (10, 200, 10, 90)  # semi-transparent pixels keep their alpha
        state = pp.extract([character()], pp.auto_profile())
        m = pp.Mapper(pp.auto_profile(), state)
        out, _ = m.apply(frame)
        solid = out[..., 3] > 0
        used = {pp.hexc(c) for c in out[solid][:, :3]}
        self.assertTrue(used <= set(m.output))
        np.testing.assert_array_equal(out[..., 3], frame[..., 3])

    def test_rules_merge_keep_and_priority(self):
        state = pp.extract([character()], pp.auto_profile())
        base = pp.Mapper(pp.auto_profile(), state)
        skin_out = base.output[base.index(np.array([SKIN]))[0]]
        profile = pp.normalize({"rules": [
            {"id": "a", "from": pp.hexc(LIP), "range": 4, "action": "keep"},
            {"id": "b", "from": pp.hexc(LIP), "range": 30, "action": "merge", "to": "#123456"},
        ]})
        m = pp.Mapper(profile, state)
        out = [m.output[i] for i in m.index(np.array([LIP, (240, 110, 120), SKIN]))]
        self.assertEqual(out[0], pp.hexc(LIP))  # first rule wins
        self.assertEqual(out[1], "#123456")  # outside the first rule, inside the second
        self.assertEqual(out[2], skin_out)  # outside every rule: nearest palette colour
        profile["rules"][0]["enabled"] = False
        self.assertEqual(pp.Mapper(profile, state).output[pp.Mapper(profile, state).index(np.array([LIP]))[0]], "#123456")

    def test_fixed_palette_merge_hands_pixels_to_target(self):
        profile = pp.normalize({"palette": {"source": "fixed", "colors": [
            {"rgb": pp.hexc(SKIN)}, {"rgb": pp.hexc(OUTLINE)}, {"rgb": pp.hexc(HAIR)},
            {"rgb": pp.hexc(LIP), "merge": pp.hexc(SKIN)}]}})
        m = pp.Mapper(profile, pp.extract([character()], profile))
        out, _ = m.apply(character())
        self.assertNotIn(pp.hexc(LIP), {pp.hexc(c) for c in out[out[..., 3] > 0][:, :3]})
        self.assertNotIn(pp.hexc(LIP), m.used)
        with self.assertRaises(ValueError):
            pp.normalize({"palette": {"source": "fixed", "colors": [{"rgb": "#000000", "merge": "#ffffff"}]}})

    def test_accent_protection_restores_cells_with_an_uneven_crop_and_never_paints_outline(self):
        source = character(300)
        crop = (10, 10, 290, 290)  # 280 px onto 128: not an integer factor
        region = source[10:290, 10:290]
        sprite = np.asarray(Image.fromarray(region).resize((128, 128), Image.Resampling.NEAREST)).copy()
        lip = np.all(sprite[..., :3] == LIP, -1)
        sprite[lip, :3] = SKIN  # the sampler missed the mouth
        state = pp.extract([source], pp.auto_profile())
        m = pp.Mapper(pp.auto_profile(), state)
        plain, _ = m.apply(sprite)
        out, changed = m.apply(sprite, source, crop)
        self.assertTrue(changed.any())
        restored = {pp.hexc(c) for c in out[changed][:, :3]}
        self.assertTrue(all(close([c], LIP, 8) for c in restored), restored)
        dark = m.lab[m.frame_index(plain)[plain[..., 3] > 0], 0] < m.mapping["outline_lightness"]
        self.assertFalse((changed[plain[..., 3] > 0] & dark).any())

    def test_accents_only_take_colours_within_their_reach(self):
        state = {"colors": [{"rgb": "#553829", "share": 0.5}, {"rgb": "#732c2b", "share": 0.01, "accent": True},
                            {"rgb": "#f0e0d0", "share": 0.49}]}
        nose = np.array([[0x68, 0x50, 0x48]])  # grey-brown nose: nearest to the red accent, but 9 ΔE away
        wide = pp.normalize({"mapping": {"accent_radius": 30}})
        self.assertEqual(pp.Mapper(wide, state).output[pp.Mapper(wide, state).index(nose)[0]], "#732c2b")
        m = pp.Mapper(pp.auto_profile(), state)
        self.assertEqual(m.output[m.index(nose)[0]], "#553829")
        self.assertEqual(m.output[m.index(np.array([[0x70, 0x2e, 0x2c]]))[0]], "#732c2b")  # its own colours stay

    def test_rules_follow_a_merged_colour_and_come_back_when_it_is_unmerged(self):
        colors = [{"rgb": "#202020"}, {"rgb": "#c08060"}, {"rgb": "#40c040"}]
        rules = [{"id": "reach", "from": "#c08060", "range": 12, "action": "merge", "to": "#c08060"},
                 {"id": "into", "from": "#d0d0d0", "range": 4, "action": "merge", "to": "#c08060"}]
        sample = np.array([[0xc0, 0x80, 0x60], [0xd0, 0xd0, 0xd0]])
        merged = pp.normalize({"palette": {"source": "fixed", "colors": [*colors[:1], {**colors[1], "merge": "#40c040"}, colors[2]]},
                               "rules": rules})
        m = pp.Mapper(merged, pp.extract([character()], merged))
        self.assertNotIn("#c08060", m.used)
        self.assertEqual([m.output[i] for i in m.index(sample)], ["#40c040", "#40c040"])
        plain = pp.normalize({"palette": {"source": "fixed", "colors": colors}, "rules": rules})
        m = pp.Mapper(plain, pp.extract([character()], plain))
        self.assertEqual([m.output[i] for i in m.index(sample)], ["#c08060", "#c08060"])

    def test_fixed_palettes_are_never_auto_merged(self):
        colors = [{"rgb": pp.hexc(c)} for c in (SKIN, OUTLINE, HAIR, (SKIN[0] - 4, SKIN[1] - 4, SKIN[2] - 4))]
        profile = pp.normalize({"palette": {"source": "fixed", "colors": colors}, "mapping": {"merge_threshold": 30}})
        self.assertEqual(len(pp.extract([character()], profile)["colors"]), 4)

    def test_cell_cover_matches_an_area_resize_of_every_mask(self):
        labels = np.random.default_rng(5).integers(-1, 6, (280, 280))
        for size in ((128, 128), (64, 64), (280, 280)):
            fast = pp.cell_cover(labels, [1, 4], size)
            slow = np.stack([pp.area_resize(labels == v, size) for v in (1, 4)])
            np.testing.assert_allclose(fast, slow, atol=1e-9)

    def test_profile_validation(self):
        for bad in ({"schema": 2}, {"palette": {"count": 2}}, {"mapping": {"lightness_weight": 9}},
                    {"rules": [{"from": "#zzzzzz", "action": "keep"}]}, {"rules": [{"from": "#000000", "action": "swap"}]},
                    {"name": ""}, {"name": "a\nb"}, {"palette": {"source": "fixed", "colors": []}}):
            with self.assertRaises(ValueError, msg=bad):
                pp.normalize(bad)
        self.assertEqual(pp.normalize({})["mapping"], pp.auto_profile()["mapping"])
        twins = pp.normalize({"rules": [{"id": "a", "from": "#000000", "action": "keep"},
                                        {"id": "a", "from": "#ffffff", "action": "keep"}, {"from": "#ff0000", "action": "keep"},
                                        {"id": "r3", "from": "#00ff00", "action": "keep"}]})["rules"]
        self.assertEqual(len({r["id"] for r in twins}), 4)
        long = pp.normalize({"rules": [{"id": "a" * 31, "from": "#000000", "action": "keep"}] * 3})
        self.assertEqual(pp.normalize(long), long)  # renamed ids are stable across saves
        self.assertEqual(len({r["id"] for r in long["rules"]}), 3)

    def test_builtin_presets_and_new_mapping_validation(self):
        self.assertEqual(pp.BUILTIN_IDS, ("auto", "crisp-pixel", "edge-pixel", "clean-key"))
        all_builtins = pp.builtin_profiles()
        self.assertEqual(tuple(all_builtins), pp.BUILTIN_IDS)
        for pid in pp.BUILTIN_IDS:
            prof = pp.builtin_profile(pid)
            self.assertEqual(prof["name"], pid)
            self.assertEqual(pp.normalize(prof), prof)
            self.assertEqual(all_builtins[pid], prof)
        self.assertEqual(pp.builtin_profile("auto"), pp.auto_profile())
        self.assertEqual(pp.builtin_profile("crisp-pixel")["mapping"]["sample_mode"], "mode_vote")
        self.assertTrue(pp.builtin_profile("crisp-pixel")["mapping"]["temporal_lock"])
        self.assertEqual(pp.builtin_profile("crisp-pixel")["mapping"]["accent_cover"], 0.30)
        self.assertEqual(pp.builtin_profile("edge-pixel")["mapping"]["sample_mode"], "edge_snapped")
        self.assertEqual(pp.builtin_profile("edge-pixel")["mapping"]["lightness_weight"], 1.6)
        self.assertEqual(pp.builtin_profile("clean-key")["mapping"]["despill"], "auto")
        self.assertEqual(pp.builtin_profile("clean-key")["mapping"]["temporal_motion_max"], 4.0)
        self.assertEqual(pp.builtin_profile("clean-key")["mapping"]["temporal_tv_max"], 0.65)
        with self.assertRaises(ValueError):
            pp.builtin_profile("no-such-preset")
        for bad in (
            {"mapping": {"sample_mode": "nearest"}},
            {"mapping": {"despill": "blue"}},
            {"mapping": {"despill_max_px": 0}},
            {"mapping": {"despill_max_px": 12.5}},
            {"mapping": {"despill_max_px": True}},
            {"mapping": {"temporal_motion_max": 0.1}},
            {"mapping": {"temporal_tv_max": 0.95}},
            {"mapping": {"edge_snap_warp": 1}},
            {"mapping": {"temporal_lock": "yes"}},
            {"mapping": {"temporal_hysteresis": 0}},
        ):
            with self.assertRaises(ValueError, msg=bad):
                pp.normalize(bad)
        # Digest changes whenever any new mapping parameter changes.
        state = pp.extract([character()], pp.auto_profile())
        base_digest = pp.Mapper(pp.auto_profile(), state).digest
        for pid in ("crisp-pixel", "edge-pixel", "clean-key"):
            self.assertNotEqual(pp.Mapper(pp.builtin_profile(pid), state).digest, base_digest)

    def test_same_hue_vivid_accent_reaches_darker_shades_without_pulling_dull_colours(self):
        state = {"colors": [
            {"rgb": "#553829", "share": 0.45},
            {"rgb": "#2d352d", "share": 0.25},
            {"rgb": "#f0e0d0", "share": 0.29},
            {"rgb": "#38dc38", "share": 0.01, "accent": True},
        ]}
        m = pp.Mapper(pp.auto_profile(), state)
        # Darker vivid green shade (~13.8 ΔE from #38dc38, > default 8.0 radius, <= 22.0 same-hue vivid reach).
        dark_orb = np.array([[0x22, 0xac, 0x22]])
        self.assertEqual(m.output[m.index(dark_orb)[0]], "#38dc38")
        # Low-chroma muted olive-grey still stays on base colours (never pulled by the vivid green accent).
        dull = np.array([[0x46, 0x54, 0x46]])
        self.assertNotEqual(m.output[m.index(dull)[0]], "#38dc38")
        # Beyond 22.0 ΔE even same-hue vivid shade is bounded by the cap.
        too_dark = np.array([[0x14, 0x8e, 0x14]])
        self.assertNotEqual(m.output[m.index(too_dark)[0]], "#38dc38")

    def test_despill_removes_small_boundary_spill_and_protects_interior_large_and_cyan(self):
        img = np.zeros((40, 40, 4), np.uint8)
        img[8:32, 8:32] = (*SKIN, 255)
        img[8, 10:13, :3] = (20, 230, 20)        # 3-px boundary green spill -> must be cleaned
        img[4, 15:17] = (20, 230, 20, 255)       # 2-px detached floating green spill -> must be cleaned
        img[16:18, 16:18, :3] = (20, 230, 20)    # 4-px interior green eyes -> must be protected
        img[25:32, 27:32, :3] = (20, 230, 20)    # 35-px large boundary green prop >= 12 -> must be protected
        img[8, 20:23, :3] = (40, 220, 210)       # 3-px boundary cyan gem -> must be protected
        cleaned = pp.despill_rgba(img, family="auto", max_px=12)
        np.testing.assert_array_equal(cleaned[..., 3], img[..., 3])
        np.testing.assert_array_equal(cleaned[8, 10:13, :3], np.broadcast_to(SKIN, (3, 3)))
        np.testing.assert_array_equal(cleaned[4, 15:17, :3], np.broadcast_to(SKIN, (2, 3)))
        np.testing.assert_array_equal(cleaned[16:18, 16:18, :3], img[16:18, 16:18, :3])
        np.testing.assert_array_equal(cleaned[25:32, 27:32, :3], img[25:32, 27:32, :3])
        np.testing.assert_array_equal(cleaned[8, 20:23, :3], img[8, 20:23, :3])
        # Magenta auto-detection and red-lip protection.
        m_img = np.zeros((40, 40, 4), np.uint8)
        m_img[8:32, 8:32] = (*SKIN, 255)
        m_img[8, 10:13, :3] = (240, 30, 230)     # 3-px boundary magenta spill -> cleaned
        m_img[8, 20:23, :3] = LIP                # 3-px boundary red lip -> protected
        m_img[25:32, 27:32, :3] = (240, 30, 230) # 35-px large boundary magenta prop -> protected
        m_clean = pp.despill_rgba(m_img, family="auto", max_px=12)
        np.testing.assert_array_equal(m_clean[8, 10:13, :3], np.broadcast_to(SKIN, (3, 3)))
        np.testing.assert_array_equal(m_clean[8, 20:23, :3], m_img[8, 20:23, :3])
        np.testing.assert_array_equal(m_clean[25:32, 27:32, :3], m_img[25:32, 27:32, :3])
        # Clean frame without spill is untouched.
        plain = np.zeros((32, 32, 4), np.uint8)
        plain[6:26, 6:26] = (*SKIN, 255)
        np.testing.assert_array_equal(pp.despill_rgba(plain, family="auto", max_px=12), plain)

    def test_chroma_mask_calibration_and_despill_boundaries(self):
        # Green mask: strip bright green + pale-white green fringe; protect bright teal/cyan + dark muted olive.
        g_img = np.zeros((40, 40, 4), np.uint8)
        g_img[8:32, 8:32] = (*SKIN, 255)
        g_img[8, 10:12, :3] = (20, 230, 20)      # bright green spill -> stripped
        g_img[8, 14:16, :3] = (225, 255, 225)    # pale green fringe near white -> stripped
        g_img[8, 18:20, :3] = (20, 200, 165)     # bright teal/cyan -> protected
        g_img[8, 22:24, :3] = (45, 65, 45)       # dark muted olive -> protected
        g_img[8, 26:28, :3] = (55, 72, 55)       # low-chroma muted olive -> protected
        g_mask = pp._chroma_mask(g_img[..., :3], g_img[..., 3] > 0, "green")
        self.assertTrue(g_mask[8, 10:12].all())
        self.assertTrue(g_mask[8, 14:16].all())
        self.assertFalse(g_mask[8, 18:20].any())
        self.assertFalse(g_mask[8, 22:24].any())
        self.assertFalse(g_mask[8, 26:28].any())
        g_clean = pp.despill_rgba(g_img, family="green", max_px=12)
        np.testing.assert_array_equal(g_clean[8, 10:12, :3], np.broadcast_to(SKIN, (2, 3)))
        np.testing.assert_array_equal(g_clean[8, 14:16, :3], np.broadcast_to(SKIN, (2, 3)))
        np.testing.assert_array_equal(g_clean[8, 18:20, :3], g_img[8, 18:20, :3])
        np.testing.assert_array_equal(g_clean[8, 22:24, :3], g_img[8, 22:24, :3])
        np.testing.assert_array_equal(g_clean[8, 26:28, :3], g_img[8, 26:28, :3])

        # Magenta mask: strip bright + pale-white magenta; protect crimson, blue-violet, and dark purple outline.
        m_img = np.zeros((40, 40, 4), np.uint8)
        m_img[8:32, 8:32] = (*SKIN, 255)
        m_img[8, 10:12, :3] = (200, 40, 200)     # bright magenta spill -> stripped
        m_img[8, 14:16, :3] = (255, 225, 255)    # pale magenta fringe near white -> stripped
        m_img[8, 18:20, :3] = (220, 20, 80)      # crimson/red -> protected
        m_img[8, 22:24, :3] = (85, 25, 200)      # blue-violet -> protected
        m_img[8, 26:28, :3] = (60, 40, 75)       # dark purple armor outline -> protected
        m_mask = pp._chroma_mask(m_img[..., :3], m_img[..., 3] > 0, "magenta")
        self.assertTrue(m_mask[8, 10:12].all())
        self.assertTrue(m_mask[8, 14:16].all())
        self.assertFalse(m_mask[8, 18:20].any())
        self.assertFalse(m_mask[8, 22:24].any())
        self.assertFalse(m_mask[8, 26:28].any())
        m_clean = pp.despill_rgba(m_img, family="magenta", max_px=12)
        np.testing.assert_array_equal(m_clean[8, 10:12, :3], np.broadcast_to(SKIN, (2, 3)))
        np.testing.assert_array_equal(m_clean[8, 14:16, :3], np.broadcast_to(SKIN, (2, 3)))
        np.testing.assert_array_equal(m_clean[8, 18:20, :3], m_img[8, 18:20, :3])
        np.testing.assert_array_equal(m_clean[8, 22:24, :3], m_img[8, 22:24, :3])
        np.testing.assert_array_equal(m_clean[8, 26:28, :3], m_img[8, 26:28, :3])

    def test_mode_vote_matches_dominant_source_coverage_and_keeps_alpha(self):
        # 256x256 source made of 4x4 cells: 12 px HAIR + 4 px SKIN. Box-averaged sprite shifts toward grey.
        src = np.zeros((256, 256, 4), np.uint8)
        src[32:224, 32:224] = (*HAIR, 255)
        for y in range(32, 224, 4):
            for x in range(32, 224, 4):
                src[y:y + 2, x:x + 2, :3] = SKIN
        sprite = np.asarray(Image.fromarray(src, "RGBA").resize((64, 64), Image.Resampling.BOX))
        state = {"colors": [
            {"rgb": pp.hexc(OUTLINE), "share": 0.1},
            {"rgb": pp.hexc(HAIR), "share": 0.45},
            {"rgb": "#8085b0", "share": 0.25},  # intermediate colour close to the 75/25 box average
            {"rgb": pp.hexc(SKIN), "share": 0.20},
        ]}
        prof = pp.normalize({"mapping": {"sample_mode": "mode_vote", "accent_protect": False}})
        m = pp.Mapper(prof, state)
        out, _ = m.apply(sprite, source=src, crop=(0, 0, 256, 256))
        np.testing.assert_array_equal(out[..., 3], sprite[..., 3])
        interior = out[10:54, 10:54, :3]
        self.assertTrue(np.all(interior == HAIR))
        # cell_votes agrees with cell_cover across all classes.
        sidx = m.source_index(src, (0, 0, 256, 256))
        votes = pp.cell_votes(sidx, len(m.output), (64, 64))
        cover = pp.cell_cover(sidx, list(range(len(m.output))), (64, 64))
        np.testing.assert_allclose(votes, cover, atol=1e-9)

    def test_edge_snapped_cuts_robust_cells_and_shared_cuts(self):
        # Build a 16x16 logical pixel grid with alternating 4px and 6px widths -> 80x80 source.
        widths = [4 if i % 2 == 0 else 6 for i in range(16)]
        true_cuts = np.concatenate(([0], np.cumsum(widths)))
        src = np.zeros((80, 80, 4), np.uint8)
        for gy in range(16):
            for gx in range(16):
                c = SKIN if (gx + gy) % 2 == 0 else HAIR
                src[true_cuts[gy]:true_cuts[gy + 1], true_cuts[gx]:true_cuts[gx + 1]] = (*c, 255)
        # Inject one noisy center pixel into cell (4, 4) to verify 5x5 median recovery.
        cy4 = (true_cuts[4] + true_cuts[5]) // 2
        cx4 = (true_cuts[4] + true_cuts[5]) // 2
        src_noisy = src.copy()
        src_noisy[cy4, cx4, :3] = (255, 0, 255)

        x_lines, y_lines = pp.fit_edge_cuts(src, 16, 16, allow_warp=True)
        self.assertEqual((len(x_lines), len(y_lines)), (17, 17))
        self.assertTrue(np.all(np.diff(x_lines) > 0) and np.all(np.diff(y_lines) > 0))
        self.assertLessEqual(np.max(np.abs(x_lines - true_cuts)), 1)
        self.assertLessEqual(np.max(np.abs(y_lines - true_cuts)), 1)

        rigid_x, rigid_y = pp.fit_edge_cuts(src, 16, 16, allow_warp=False)
        self.assertTrue(np.all(np.diff(rigid_x) > 0) and np.all(np.diff(rigid_y) > 0))

        recovered = pp.sample_robust_cells(src_noisy, true_cuts, true_cuts)
        self.assertEqual(tuple(recovered[4, 4, :3]), SKIN)  # noisy center recovered by 5x5 median
        self.assertEqual(tuple(recovered[5, 4, :3]), HAIR)  # coherent 3x3 keeps exact center

        shared = pp.compute_shared_cuts([src] * 8, (0, 0, 80, 80), (16, 16), allow_warp=True)
        self.assertIsNotNone(shared)
        self.assertEqual((len(shared[0]), len(shared[1])), (17, 17))

        sprite = np.asarray(Image.fromarray(src, "RGBA").resize((16, 16), Image.Resampling.NEAREST))
        state = {"colors": [{"rgb": pp.hexc(OUTLINE), "share": 0.1}, {"rgb": pp.hexc(SKIN), "share": 0.45},
                            {"rgb": pp.hexc(HAIR), "share": 0.45}]}
        m = pp.Mapper(pp.builtin_profile("edge-pixel"), state)
        mapped, _ = m.apply_sequence([sprite, sprite], sources=[src_noisy, src], crop=(0, 0, 80, 80))
        np.testing.assert_array_equal(mapped[0][..., 3], sprite[..., 3])
        self.assertEqual(tuple(mapped[0][4, 4, :3]), SKIN)

    def test_temporal_lock_stabilizes_hold_flicker_and_preserves_motion(self):
        # 5 frames of 16x16: frames 0..2 are a hold with tiny RGB jitter across the midpoint between two colours;
        # frames 3..4 move significantly (skin -> hair across half the sprite).
        c1, c2 = (120, 120, 120), (140, 140, 140)
        mid_lo, mid_hi = (129, 129, 129), (131, 131, 131)
        frames = []
        for t in range(5):
            f = np.zeros((16, 16, 4), np.uint8)
            f[2:14, 2:14] = (*SKIN, 255)
            if t < 3:
                # Frames 0 & 2 lean slightly toward c1, frame 1 flickers by 2 RGB units toward c2.
                f[6:10, 6:10, :3] = mid_hi if t == 1 else mid_lo
            else:
                f[2:14, 2:14, :3] = HAIR
                f[6:10, 6:10, :3] = c2
            frames.append(f)
        state = {"colors": [
            {"rgb": pp.hexc(SKIN), "share": 0.4}, {"rgb": pp.hexc(HAIR), "share": 0.3},
            {"rgb": pp.hexc(c1), "share": 0.15}, {"rgb": pp.hexc(c2), "share": 0.15},
        ]}
        unlocked = pp.Mapper(pp.normalize({"mapping": {"temporal_lock": False}}), state)
        u_frames, _ = unlocked.apply_sequence(frames)
        # Without temporal lock, frame 1 flickers to a different colour than frames 0 and 2.
        self.assertFalse(np.array_equal(u_frames[0][7, 7, :3], u_frames[1][7, 7, :3]))

        locked = pp.Mapper(pp.normalize({"mapping": {"temporal_lock": True, "temporal_motion_max": 3.5}}), state)
        l_frames, _ = locked.apply_sequence(frames)
        # Hold run 0..2 is locked to ONE consistent colour with zero flicker.
        np.testing.assert_array_equal(l_frames[0][6:10, 6:10, :3], l_frames[1][6:10, 6:10, :3])
        np.testing.assert_array_equal(l_frames[1][6:10, 6:10, :3], l_frames[2][6:10, 6:10, :3])
        # Real motion in frames 3..4 is preserved (not overwritten by frames 0..2).
        self.assertEqual(tuple(l_frames[3][3, 3, :3]), HAIR)
        self.assertEqual(tuple(l_frames[3][7, 7, :3]), c2)
        for orig, res in zip(frames, l_frames):
            np.testing.assert_array_equal(res[..., 3], orig[..., 3])

    def test_temporal_hysteresis_kills_borderline_edge_flicker_on_unlocked_motion_frames(self):
        # 2 frames with large global motion (raw_energy >> temporal_motion_max so NO hold run),
        # plus one stationary 50/50 edge cell whose vote shifts from 55/45 (c1) to 45/55 (c2) (drgb <= 1.5, tv = 0.10).
        c1, c2 = (120, 120, 120), (130, 130, 130)
        src0 = np.zeros((64, 64, 4), np.uint8)
        src1 = np.zeros((64, 64, 4), np.uint8)
        src0[8:56, 8:56] = (*SKIN, 255)
        src1[8:56, 8:56] = (*HAIR, 255)  # big global change -> raw_energy >> 3.5 -> no hold run!
        # Cell (0,0) of a 16x16 sprite corresponds to source [0:4, 0:4] (16 pixels); use cell (2,2) -> [8:12, 8:12].
        # Frame 0: 9 px c1 + 7 px c2 (56.25% c1). Frame 1: 7 px c1 + 9 px c2 (43.75% c1, 56.25% c2).
        # drgb = |mean(src1)-mean(src0)| = (2/16)*10 = 1.25 <= 1.5, tv = 2/16 = 0.125 <= 0.30, prev_p = 0.4375 >= 0.25!
        src0[8:12, 8:12, :3] = c2
        src0[8:10, 8:12, :3] = c1
        src0[10, 8, :3] = c1
        src1[8:12, 8:12, :3] = c2
        src1[8:10, 8:11, :3] = c1
        src1[10, 8, :3] = c1
        sprites = [np.asarray(Image.fromarray(s, "RGBA").resize((16, 16), Image.Resampling.NEAREST)) for s in (src0, src1)]
        state = {"colors": [
            {"rgb": pp.hexc(SKIN), "share": 0.4}, {"rgb": pp.hexc(HAIR), "share": 0.4},
            {"rgb": pp.hexc(c1), "share": 0.1}, {"rgb": pp.hexc(c2), "share": 0.1},
        ]}
        no_hyst = pp.Mapper(pp.normalize({"mapping": {"sample_mode": "mode_vote", "temporal_lock": True,
                                                      "temporal_hysteresis": False, "accent_protect": False}}), state)
        nh, _ = no_hyst.apply_sequence(sprites, sources=[src0, src1], crop=(0, 0, 64, 64))
        self.assertEqual(tuple(nh[0][2, 2, :3]), c1)
        self.assertEqual(tuple(nh[1][2, 2, :3]), c2)  # flickers without hysteresis

        with_hyst = pp.Mapper(pp.normalize({"mapping": {"sample_mode": "mode_vote", "temporal_lock": True,
                                                        "temporal_hysteresis": True, "accent_protect": False}}), state)
        wh, _ = with_hyst.apply_sequence(sprites, sources=[src0, src1], crop=(0, 0, 64, 64))
        self.assertEqual(tuple(wh[0][2, 2, :3]), c1)
        self.assertEqual(tuple(wh[1][2, 2, :3]), c1)  # hysteresis keeps c1!
        self.assertEqual(tuple(wh[1][8, 8, :3]), HAIR)  # global motion unaffected

    def test_temporal_lock_guards_accents_outline_and_keeps_edge_pixel_warped_cuts(self):
        # 1. Hold-run locking & hysteresis never overwrite protected accents with non-accents,
        #    never overwrite outline-dark pixels, and never insert outline-dark pixels.
        dark_out = (58, 58, 58)   # OKLab L ~ 0.348 < 0.36 -> outline-dark
        mid_grey = (72, 72, 72)   # OKLab L ~ 0.402 >= 0.36 -> non-dark, close RGB so drgb <= 1.5
        accent = (220, 60, 70)    # LIP accent
        state = {"colors": [
            {"rgb": pp.hexc(dark_out), "share": 0.25},
            {"rgb": pp.hexc(mid_grey), "share": 0.25},
            {"rgb": pp.hexc(SKIN), "share": 0.25},
            {"rgb": pp.hexc(HAIR), "share": 0.24},
            {"rgb": pp.hexc(accent), "share": 0.01, "accent": True},
        ]}
        # 3-frame hold on 16x16 sprite / 64x64 source (4x4 = 16 subpixels per cell).
        srcs = []
        for t in range(3):
            s = np.zeros((64, 64, 4), np.uint8)
            s[8:56, 8:56] = (*SKIN, 255)
            # Cell (4, 4) -> [16:20, 16:20]: 6/16 (37.5%) accent on frames 0 & 2 (restored!), 5/16 (31.25%) on frame 1.
            # Aggregated votes favor SKIN (31/48 > 17/48), yet protected accents on frames 0 & 2 must NOT be overwritten.
            s[16:20, 16:20, :3] = SKIN
            s[16, 16:20, :3] = accent
            s[17, 16:18 if t != 1 else 17, :3] = accent
            # Cell (6, 6) -> [24:28, 24:28]: frame 0 has 9/16 dark_out (mapped dark_out), frames 1 & 2 have 9/16 mid_grey.
            s[24:28, 24:28, :3] = mid_grey if t != 0 else dark_out
            s[24:26, 24:27, :3] = dark_out if t != 0 else mid_grey
            s[26, 24, :3] = dark_out if t != 0 else mid_grey
            # Cell (8, 8) -> [32:36, 32:36]: frames 0 & 1 have 9/16 dark_out, frame 2 has 9/16 mid_grey (must not insert dark_out).
            # Give (8, 9) a mid_grey neighbour so (8, 8) is not a 1px isolated speckle when despeckle=True.
            s[32:36, 36:40, :3] = mid_grey
            s[32:36, 32:36, :3] = dark_out if t != 2 else mid_grey
            s[32:34, 32:35, :3] = mid_grey if t != 2 else dark_out
            s[34, 32, :3] = mid_grey if t != 2 else dark_out
            srcs.append(s)
        sprites = [np.asarray(Image.fromarray(s, "RGBA").resize((16, 16), Image.Resampling.NEAREST)) for s in srcs]
        m = pp.Mapper(pp.normalize({"mapping": {
            "sample_mode": "mode_vote", "temporal_lock": True, "temporal_hysteresis": True,
            "accent_protect": True, "accent_cover": 0.34, "despeckle": True,
        }}), state)
        out, masks = m.apply_sequence(sprites, sources=srcs, crop=(0, 0, 64, 64))
        self.assertEqual(tuple(out[0][4, 4, :3]), accent)
        self.assertEqual(tuple(out[2][4, 4, :3]), accent)
        self.assertTrue(masks[0][4, 4] and masks[2][4, 4])
        self.assertEqual(tuple(out[0][6, 6, :3]), dark_out)   # outline-dark never overwritten
        self.assertEqual(tuple(out[2][8, 8, :3]), mid_grey)   # outline-dark never inserted
        # Every True entry in masks[t] must actually be a protected accent colour in mapped[t].
        accent_rgbs = {tuple(m.rgb[i].tolist()) for i in m.small_idx}
        for frame_out, mask in zip(out, masks):
            for y, x in zip(*np.nonzero(mask)):
                self.assertIn(tuple(frame_out[y, x, :3].tolist()), accent_rgbs)

        # 2. Motion frames (no hold run): hysteresis also respects accent & outline-dark guards.
        m_src0 = np.zeros((64, 64, 4), np.uint8)
        m_src1 = np.zeros((64, 64, 4), np.uint8)
        m_src0[8:56, 8:56] = (*SKIN, 255)
        m_src1[8:56, 8:56] = (*HAIR, 255)  # large global motion -> no hold run
        # Cell (4, 4): frame 0 has 5/16 accent (SKIN), frame 1 has 6/16 accent (restored LIP). drgb small, tv small.
        for s_arr, n_acc in ((m_src0, 5), (m_src1, 6)):
            s_arr[16:20, 16:20, :3] = SKIN
            s_arr[16, 16:20, :3] = accent
            s_arr[17, 16:16 + (n_acc - 4), :3] = accent
        # Cell (6, 6): frame 0 = mid_grey (9/16), frame 1 = dark_out (9/16) -> hysteresis must not overwrite dark_out.
        m_src0[24:28, 24:28, :3] = mid_grey
        m_src0[24:26, 24:27, :3] = dark_out
        m_src0[26, 24, :3] = dark_out
        m_src1[24:28, 24:28, :3] = dark_out
        m_src1[24:26, 24:27, :3] = mid_grey
        m_src1[26, 24, :3] = mid_grey
        # Cell (8, 8): frame 0 = dark_out (9/16), frame 1 = mid_grey (9/16) -> hysteresis must not insert dark_out.
        m_src0[32:36, 36:40, :3] = mid_grey
        m_src1[32:36, 36:40, :3] = mid_grey
        m_src0[32:36, 32:36, :3] = dark_out
        m_src0[32:34, 32:35, :3] = mid_grey
        m_src0[34, 32, :3] = mid_grey
        m_src1[32:36, 32:36, :3] = mid_grey
        m_src1[32:34, 32:35, :3] = dark_out
        m_src1[34, 32, :3] = dark_out
        m_sprites = [np.asarray(Image.fromarray(s, "RGBA").resize((16, 16), Image.Resampling.NEAREST)) for s in (m_src0, m_src1)]
        m_out, m_masks = m.apply_sequence(m_sprites, sources=[m_src0, m_src1], crop=(0, 0, 64, 64))
        self.assertEqual(tuple(m_out[1][4, 4, :3]), accent)
        self.assertTrue(m_masks[1][4, 4])
        self.assertEqual(tuple(m_out[1][6, 6, :3]), dark_out)
        self.assertEqual(tuple(m_out[1][8, 8, :3]), mid_grey)

        # 3. edge-pixel holds must lock using mode of run_idxs, preserving warped cuts (not uniform cell_votes).
        # 160x160 -> 16x16 (step=10, win=4) with alternating 14px / 6px cells on BOTH axes:
        # warped cell (1, 1) is [14:20, 14:20] (36 px), while uniform cell (1, 1) is [10:20, 10:20] (100 px),
        # so 64% of the uniform cell belongs to neighbours (SKIN) while 100% of the warped cell is c1/c2!
        widths = [14 if i % 2 == 0 else 6 for i in range(16)]
        true_cuts = np.concatenate(([0], np.cumsum(widths)))
        c1, c2 = (120, 120, 120), (140, 140, 140)
        mid_lo, mid_hi = (129, 129, 129), (131, 131, 131)
        base_src = np.zeros((160, 160, 4), np.uint8)
        for gy in range(16):
            for gx in range(16):
                c = c1 if (gx % 2 == 1 and gy % 2 == 1) else SKIN
                base_src[true_cuts[gy]:true_cuts[gy + 1], true_cuts[gx]:true_cuts[gx + 1]] = (*c, 255)
        # Frames 0 & 2 lean toward c1, frame 1 flickers by 2 RGB units toward c2 at warped cell (1, 1):
        # drgb <= 2 so hold-run locking fires; uniform cell_votes would vote SKIN (64%), while run_idxs mode keeps c1!
        s0 = base_src.copy()
        s1 = base_src.copy()
        s2 = base_src.copy()
        s0[true_cuts[1]:true_cuts[2], true_cuts[1]:true_cuts[2], :3] = mid_lo
        s1[true_cuts[1]:true_cuts[2], true_cuts[1]:true_cuts[2], :3] = mid_hi
        s2[true_cuts[1]:true_cuts[2], true_cuts[1]:true_cuts[2], :3] = mid_lo
        e_srcs = [s0, s1, s2]
        e_sprites = [np.asarray(Image.fromarray(s, "RGBA").resize((16, 16), Image.Resampling.NEAREST)) for s in e_srcs]
        e_state = {"colors": [
            {"rgb": pp.hexc(OUTLINE), "share": 0.1}, {"rgb": pp.hexc(SKIN), "share": 0.6},
            {"rgb": pp.hexc(c1), "share": 0.15}, {"rgb": pp.hexc(c2), "share": 0.15},
        ]}
        edge_m = pp.Mapper(pp.builtin_profile("edge-pixel"), e_state)
        e_out, _ = edge_m.apply_sequence(e_sprites, sources=e_srcs, crop=(0, 0, 160, 160))
        for frame_out in e_out:
            self.assertEqual(tuple(frame_out[1, 1, :3]), c1)


class ProjectTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="Studio 色板 ")
        self.addCleanup(t.cleanup)
        # Resolved: Windows runners hand out an 8.3 short temp path (RUNNER~1) that Studio expands.
        self.temp = Path(t.name).resolve()
        self.studio = Studio(self.temp / "home")
        self.addCleanup(self.studio.close)
        root = self.root = self.temp / "project"
        root.mkdir()
        self.p = self.studio.open(root, create=True, name="Palette")
        self.id = self.p.get("id")
        files = []
        for i in range(3):
            path = self.temp / f"{i}.png"
            Image.fromarray(character(offset=i * 2)).save(path)
            files.append(path)
        master = self.p.import_png(files[0], name="S master")
        self.p.set("masters", {"S": master["id"]})
        sid, rid = project.uid(), project.uid()
        self.source = self.p.put("source", pixels.ingest(root, self.p.owned("assets", sid), files, label="Walk", direction="S",
                                                         mode="rgba", provenance={"provider": "imported-png"}), sid)
        # As in the worker, a render is stored under its pixel job's run folder id.
        self.render = self.p.put("render", pixels.process(root, self.p.owned("runs", rid) / "sprites", self.source, {}), rid)
        self.out = self.temp / "out"
        self.out.mkdir()

    def call(self, method, **args):
        return self.studio.dispatch(method, {"project": self.id, **args})

    def enable(self, **profile):
        value = {"enabled": True, "profile": pp.normalize(profile), "profile_id": "auto", "samples": []}
        self.call("post.save", settings=value)
        return self.p.get("postprocess")

    def export(self):
        return Path(self.call("sprites.export", folder=str(self.out), ids=[self.render["id"]], sizes=[128])["folder"])

    def test_defaults_are_off_and_export_keeps_every_pixel(self):
        self.assertIsNone(self.p.get("postprocess"))
        self.assertFalse(post.settings(self.p)["enabled"])
        target = self.export()
        variant = self.render["variants"][0]
        for row in variant["frames"]:
            name = Path(row["path"]).name
            with Image.open(target / "Walk-S/128/frames" / name) as exported, Image.open(self.root / row["path"]) as own:
                self.assertEqual((exported.mode, exported.tobytes()), (own.mode, own.tobytes()))
        self.assertNotIn("palette_rgb", json.loads((target / "Walk-S/128/animation.json").read_text(encoding="utf-8")))
        self.assertFalse((target / "palette.gpl").exists())
        self.assertNotIn("postprocess", json.loads((target / "character.json").read_text(encoding="utf-8")))

    def test_enabled_export_writes_palette_files_and_consistent_atlas(self):
        saved = self.enable(rules=[{"id": "x", "from": pp.hexc(SKIN), "range": 3, "action": "merge", "to": "#ff8800"}])
        self.assertTrue(saved["palette"]["colors"] and saved["digest"])
        target = self.export()
        for name in ("palette.gpl", "palette.hex", "postprocess-profile.json"):
            self.assertTrue((target / name).is_file(), name)
        hexes = (target / "palette.hex").read_text().split()
        self.assertIn("ff8800", hexes)
        manifest = json.loads((target / "Walk-S/128/animation.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["postprocess"]["digest"], saved["digest"])
        self.assertTrue(manifest["postprocess"]["accent_protection"])
        atlas = np.asarray(Image.open(target / "Walk-S/128/atlas.png").convert("RGBA"))
        for frame in manifest["frames"]:
            image = np.asarray(Image.open(target / "Walk-S/128" / frame["path"]).convert("RGBA"))
            x, y, w, h = frame["region"]
            np.testing.assert_array_equal(atlas[y:y + h, x:x + w], image)
            solid = image[image[..., 3] > 0][:, :3]
            self.assertTrue({c.lstrip("#") for c in {pp.hexc(c) for c in solid}} <= set(hexes))
            self.assertIn("source_index", frame)
        sums = dict(reversed(line.split("  ", 1)) for line in (target / "SHA256SUMS.txt").read_text().splitlines())
        for path, digest in sums.items():
            self.assertEqual(core.digest(target / path), digest, path)
        self.assertIn("palette.gpl", sums)
        self.assertFalse((target / ".post").exists())
        character = json.loads((target / "character.json").read_text(encoding="utf-8"))
        self.assertEqual(character["postprocess"]["palette"], "palette.hex")
        # The finished render itself is untouched.
        variant = self.render["variants"][0]
        self.assertEqual(core.digest(self.root / variant["manifest"]), variant["sha256"])
        original = json.loads((self.root / variant["manifest"]).read_text(encoding="utf-8"))
        for frame in original["frames"]:
            self.assertEqual(core.digest(self.root / Path(variant["manifest"]).parent / frame["path"]), frame["sha256"])

    def test_canvas_frames_come_from_a_cache_that_follows_the_settings(self):
        path = self.render["variants"][0]["frames"][0]["path"]
        self.assertEqual(self.studio.dispatch("post.asset", {"project": self.id, "path": path}), str(self.root / path))
        first = self.enable()
        cached = Path(self.studio.dispatch("post.asset", {"project": self.id, "path": path}))
        self.assertTrue(cached.is_relative_to(self.root / "post-cache" / first["digest"]))
        second = self.enable(mapping={"lightness_weight": 2.5})
        self.assertNotEqual(first["digest"], second["digest"])
        again = Path(self.studio.dispatch("post.asset", {"project": self.id, "path": path}))
        self.assertTrue(again.is_relative_to(self.root / "post-cache" / second["digest"]))
        self.assertFalse((self.root / "post-cache" / first["digest"]).exists())
        with self.assertRaises(ValueError):
            self.studio.dispatch("post.asset", {"project": self.id, "path": self.source["frames"][0]["path"]})

    def test_a_canvas_frame_that_cannot_be_processed_shows_the_finished_frame_and_says_why(self):
        path = self.render["variants"][0]["frames"][0]["path"]
        self.enable()
        self.assertIsNone(self.studio.current()["project"]["postprocess_issue"])
        shutil.rmtree(self.root / "post-cache", ignore_errors=True)
        good = (self.root / path).read_bytes()
        (self.root / path).write_bytes(b"not a png")  # a damaged finished frame
        self.assertEqual(self.studio.dispatch("post.asset", {"project": self.id, "path": path}), str(self.root / path))
        self.assertTrue(self.studio.current()["project"]["postprocess_issue"])
        self.assertIsNone(self.studio.post.issue(self.root, []))  # only versions still in the project count
        gone = "/".join(["runs", "r-gone", *Path(path).parts[2:]])
        with self.assertRaises(ValueError):  # a deleted version is not a post-processing failure
            self.studio.dispatch("post.asset", {"project": self.id, "path": gone})
        self.assertEqual(set(self.studio.post.issues[str(self.root)]), {self.render["id"]})
        (self.root / path).write_bytes(good)
        self.enable(mapping={"lightness_weight": 2.5})  # saving new settings starts over
        self.assertIsNone(self.studio.current()["project"]["postprocess_issue"])

    def test_source_frames_are_resolved_for_new_old_and_repaired_renders(self):
        inputs = pixels.original_inputs(self.p, self.render)
        self.assertEqual([str(p) for p in inputs["paths"]], [str(self.root / r["path"]) for r in self.source["frames"]])
        old = {k: v for k, v in self.render.items() if k != "inputs"}
        self.assertEqual(pixels.original_inputs(self.p, old)["paths"], inputs["paths"])
        run = self.root / "runs" / old["id"] / "edge-repair"
        run.mkdir(parents=True)
        core.write_json(run / "repaired.json", {"frames": [{"path": self.source["frames"][0]["path"]}] * 3})
        self.assertEqual(pixels.original_inputs(self.p, old)["paths"], [inputs["paths"][0]] * 3)
        moved = {**old, "options": {**old["options"], "foot_contact": {}}}
        self.assertIsNone(pixels.original_inputs(self.p, moved))

    def test_dialog_preview_colours_and_pick(self):
        value = {"enabled": False, "profile": pp.auto_profile(), "samples": []}
        result = self.call("post.preview", settings=value, render=self.render["id"], size=128)
        self.assertTrue(result["protected"])
        self.assertEqual(len(result["frames"]), 3)
        file = self.studio.dispatch("post.file", {"batch": result["batch"], "name": result["frames"][0]["post"]})
        self.assertTrue(Path(file).is_file())
        for batch, name in ((result["batch"], "../x.png"), ("r-1", "0-post.png"), (result["batch"], "9-post.png")):
            with self.assertRaises(ValueError):
                self.studio.dispatch("post.file", {"batch": batch, "name": name})
        picked = self.call("post.pick", render=self.render["id"], size=128, frame=0, x=64, y=50)
        self.assertTrue(picked.startswith("#"))
        self.assertIsNone(self.call("post.pick", render=self.render["id"], size=128, frame=0, x=0, y=0))
        marked = self.call("post.preview", settings=value, render=self.render["id"], size=128,
                           highlight={"from": picked, "range": 4})
        self.assertGreater(marked["highlighted"][0], 0)
        groups = result["members"]
        self.assertEqual(set(groups) - set(result["output"]), set())  # every group is a final colour
        self.assertAlmostEqual(sum(g["share"] for g in groups.values()), 1, places=3)
        for group in groups.values():  # shades: [colour, share, colours, range that reaches all of them]
            self.assertTrue(all(len(row) == 4 and 1 <= row[3] <= pp.RULE_RANGE[1] for row in group["top"]))
            self.assertEqual(sum(row[2] for row in group["top"]) <= group["colors"], True)
        biggest = max(groups, key=lambda c: groups[c]["share"])
        lit = self.call("post.preview", settings=value, render=self.render["id"], size=128, highlight={"output": biggest})
        self.assertGreater(lit["highlighted"][0], 0)
        table = self.call("post.colors", render=self.render["id"], size=128)
        self.assertIn(picked, table["rgb"])
        self.assertEqual(len(table["lab"]), 3 * len(table["rgb"]))
        self.assertAlmostEqual(sum(table["share"]) + table["rest"], 1, places=4)
        self.assertFalse(self.p.get("postprocess"))  # previews never save

    def test_profiles_save_import_export_and_delete(self):
        profile = pp.normalize({"name": "Warm", "mapping": {"lightness_weight": 2.0}})
        saved = self.studio.dispatch("post.profile.save", {"profile": profile})
        self.assertIn("Warm", [row["name"] for row in saved["profiles"]])
        exported = Path(self.studio.dispatch("post.profile.export", {"profile": profile, "path": str(self.temp / "warm")}))
        self.assertEqual(exported, self.temp / "warm")  # exactly the file the save dialog chose
        imported = self.studio.dispatch("post.profile.import", {"path": str(exported)})
        self.assertNotEqual(imported["id"], saved["id"])
        self.assertEqual(sum(row["name"] == "Warm" for row in imported["profiles"]), 2)
        self.assertEqual(next(r for r in imported["profiles"] if r["id"] == imported["id"])["profile"], profile)
        bad = self.temp / "bad.json"
        for data in ({"format": "h3-studio-postprocess", "profile": {"mapping": {"accent_cover": 5}}},
                     {"profile": profile}, [1, 2]):
            bad.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                self.studio.dispatch("post.profile.import", {"path": str(bad)})
        with self.assertRaises(ValueError):
            self.studio.dispatch("post.profile.delete", {"id": "auto"})
        left = self.studio.dispatch("post.profile.delete", {"id": saved["id"]})["profiles"]
        self.assertNotIn(saved["id"], [row["id"] for row in left])

    def test_turning_off_works_without_samples_and_preview_can_be_superseded(self):
        self.enable()
        master = self.root / self.p.artifact(self.p.get("masters")["S"], "image")["path"]
        master.unlink()  # the palette can no longer be rebuilt
        off = {"enabled": False, "profile": pp.auto_profile(), "profile_id": "auto", "samples": []}
        self.call("post.save", settings=off)
        self.assertFalse(self.p.get("postprocess")["enabled"])
        self.assertIn("issue", self.call("post.state"))
        path = self.render["variants"][0]["frames"][0]["path"]
        self.assertEqual(self.studio.dispatch("post.asset", {"project": self.id, "path": path}), str(self.root / path))
        with self.assertRaises(OSError):
            self.call("post.save", settings={**off, "enabled": True})
        palette = pp.extract([character()], pp.auto_profile())
        rows = self.render["variants"][0]["frames"]
        with self.assertRaises(post.Superseded):
            post.apply_rows(self.p, self.render, rows, pp.Mapper(pp.auto_profile(), palette), stop=lambda: True)

    def test_a_slow_older_preview_never_cancels_a_newer_one(self):
        value = {"enabled": False, "profile": pp.auto_profile(), "samples": []}
        args = {"settings": value, "render": self.render["id"], "size": 128}
        real, newer = post.resolve, []

        def slow(p, settings):  # while the first preview extracts its palette, a second one runs to the end
            post.resolve = real
            newer.append(post.preview(self.p, self.temp / "home", args))
            return real(p, settings)

        post.resolve = slow
        try:
            with self.assertRaises(post.Superseded):
                post.preview(self.p, self.temp / "home", args)
        finally:
            post.resolve = real
        self.assertEqual(len(newer[0]["frames"]), 3)

    def test_background_palette_resolution_never_overwrites_a_newer_save(self):
        shared = {**post.defaults(), "enabled": True}
        self.p.set("postprocess", shared)
        newer = {**post.defaults(), "enabled": False}
        real = post.resolve

        def slow(p, value):  # the user saves while the shared project's palette is being resolved
            self.p.set("postprocess", newer)
            return real(p, value)

        post.resolve = slow
        try:
            result = post.ready(self.p)
        finally:
            post.resolve = real
        self.assertFalse(result["enabled"])
        self.assertFalse(self.p.get("postprocess")["enabled"])
        saved = self.enable()
        self.assertEqual(saved["output"], post.mapper(saved, saved["palette"]).used)

    def test_mapper_cache_follows_accent_flags_and_export_checks_frames(self):
        value = {"profile": pp.auto_profile()}
        palette = pp.extract([character()], pp.auto_profile())
        flipped = {**palette, "colors": [{**c, "accent": not c.get("accent")} for c in palette["colors"]]}
        self.assertIsNot(post.mapper(value, palette), post.mapper(value, flipped))
        self.assertNotEqual(pp.Mapper(pp.auto_profile(), palette).digest, pp.Mapper(pp.auto_profile(), flipped).digest)
        self.enable()
        frame = self.root / self.render["variants"][0]["frames"][0]["path"]
        Image.fromarray(character(128)).save(frame)
        with self.assertRaisesRegex(ValueError, "modified"):
            self.export()

    def test_shared_projects_carry_settings_without_local_state(self):
        saved = self.enable(mapping={"lightness_weight": 2.0})
        shared = shares.definition(self.p.snapshot())["workspace"]["postprocess"]
        self.assertTrue(shared["enabled"])
        self.assertEqual(shared["profile"]["mapping"]["lightness_weight"], 2.0)
        self.assertIsNone(shared["palette"])
        self.assertEqual(shared["samples"], [])
        self.assertTrue(saved["palette"])

    def test_builtin_presets_library_and_sequence_cache_consistency(self):
        listed = self.studio.dispatch("post.profiles", {})
        builtin_ids = [row["id"] for row in listed if row["builtin"]]
        self.assertEqual(builtin_ids, list(pp.BUILTIN_IDS))
        for pid in pp.BUILTIN_IDS:
            with self.assertRaises(ValueError):
                self.studio.dispatch("post.profile.delete", {"id": pid})
            # Saving with a built-in id creates a new user profile instead of overwriting it.
            saved = self.studio.dispatch("post.profile.save", {"id": pid, "profile": pp.builtin_profile(pid)})
            self.assertTrue(saved["id"].startswith("u-"))
            self.studio.dispatch("post.profile.delete", {"id": saved["id"]})

        for pid in ("crisp-pixel", "edge-pixel", "clean-key"):
            prof = pp.builtin_profile(pid)
            value = {"enabled": True, "profile": prof, "profile_id": pid, "samples": []}
            self.call("post.save", settings=value)
            variant = self.render["variants"][0]
            first_path = variant["frames"][0]["path"]
            cached_first = Path(self.studio.dispatch("post.asset", {"project": self.id, "path": first_path}))
            # Sequence-aware presets cache all frames of the variant together on first request.
            for row in variant["frames"]:
                self.assertTrue((cached_first.parent / Path(row["path"]).name).is_file())
            prev = self.call("post.preview", settings=value, render=self.render["id"], size=variant["size"])
            for row, prow in zip(variant["frames"], prev["frames"]):
                c_img = np.asarray(Image.open(cached_first.parent / Path(row["path"]).name).convert("RGBA"))
                p_file = self.studio.dispatch("post.file", {"batch": prev["batch"], "name": prow["post"]})
                p_img = np.asarray(Image.open(p_file).convert("RGBA"))
                np.testing.assert_array_equal(c_img, p_img)
            # Export matches cached canvas frames pixel-for-pixel too.
            exp_out = self.temp / f"exp-{pid}"
            exp_out.mkdir()
            folder = Path(self.call("sprites.export", folder=str(exp_out), ids=[self.render["id"]], sizes=[variant["size"]])["folder"])
            for row in variant["frames"]:
                c_img = np.asarray(Image.open(cached_first.parent / Path(row["path"]).name).convert("RGBA"))
                e_img = np.asarray(Image.open(folder / f"Walk-S/{variant['size']}/frames" / Path(row["path"]).name).convert("RGBA"))
                np.testing.assert_array_equal(c_img, e_img)

    def test_legacy_project_json_normalizes_missing_mapping_keys(self):
        legacy_mapping = {
            "lightness_weight": 1.5, "accent_protect": True, "accent_cover": 0.34, "protect_share": 0.02,
            "outline_lightness": 0.36, "merge_threshold": 0.0, "despeckle": False, "accent_radius": 8.0,
        }
        legacy_profile = {**pp.auto_profile(), "mapping": legacy_mapping}
        # Case 1: legacy project without resolved palette (ready() resolves and saves using expect=value).
        self.p.set("postprocess", {
            "enabled": True, "profile": legacy_profile, "profile_id": "auto",
            "samples": [], "palette": None, "digest": None, "output": None,
        })
        loaded = post.settings(self.p)
        self.assertEqual(loaded["profile"]["mapping"], pp.auto_profile()["mapping"])
        st = self.call("post.state")
        self.assertEqual(st["settings"]["profile"]["mapping"], pp.auto_profile()["mapping"])
        self.assertTrue(st["palette"] and st["digest"])
        prev = self.call("post.preview", settings=loaded, render=self.render["id"], size=128)
        self.assertEqual(len(prev["frames"]), 3)
        # Case 2: legacy project WITH an existing palette & stale old-schema digest.
        self.p.set("postprocess", {
            "enabled": True, "profile": legacy_profile, "profile_id": "auto",
            "samples": [], "palette": st["palette"], "digest": "legacy-8-key-digest", "output": st["output"],
        })
        first_path = self.render["variants"][0]["frames"][0]["path"]
        cached = Path(self.studio.dispatch("post.asset", {"project": self.id, "path": first_path}))
        self.assertTrue(cached.is_file())
        exported = self.export()
        exported_prof = json.loads((exported / "postprocess-profile.json").read_text(encoding="utf-8"))
        self.assertEqual(exported_prof["mapping"], pp.auto_profile()["mapping"])

    def test_despill_auto_without_temporal_lock_matches_preview_and_export(self):
        # Build a 3-frame clip where frame 0 has 1px magenta boundary spill (0 green) and frames 1..2 each have
        # 4px green boundary spill (0 magenta). Sequence-level despill="auto" picks "green" (8 > 1), whereas
        # single-frame despill="auto" on frame 0 would mistakenly pick "magenta".
        spill_files = []
        for i in range(3):
            img = np.zeros((256, 256, 4), np.uint8)
            img[64:192, 64:192] = (*SKIN, 255)
            img[64:192, 64:68, :3] = OUTLINE
            if i == 0:
                img[64:66, 120:122, :3] = (240, 30, 230)  # small magenta spill on frame 0 only
            else:
                img[64:68, 120:126, :3] = (20, 230, 20)   # larger total green spill across frames 1..2
            path = self.temp / f"spill-{i}.png"
            Image.fromarray(img, "RGBA").save(path)
            spill_files.append(path)
        sid, rid = project.uid(), project.uid()
        src_item = self.p.put("source", pixels.ingest(
            self.root, self.p.owned("assets", sid), spill_files, label="Spill", direction="S",
            mode="rgba", provenance={"provider": "imported-png"},
        ), sid)
        rnd = self.p.put("render", pixels.process(self.root, self.p.owned("runs", rid) / "sprites", src_item, {}), rid)
        prof = pp.normalize({"mapping": {"sample_mode": "sprite", "despill": "auto", "temporal_lock": False}})
        value = {"enabled": True, "profile": prof, "profile_id": "auto", "samples": []}
        self.call("post.save", settings=value)
        variant = rnd["variants"][0]
        cached_first = Path(self.studio.dispatch("post.asset", {"project": self.id, "path": variant["frames"][0]["path"]}))
        for row in variant["frames"]:
            self.assertTrue((cached_first.parent / Path(row["path"]).name).is_file())
        prev = self.call("post.preview", settings=value, render=rnd["id"], size=variant["size"])
        exp_out = self.temp / "exp-despill-auto"
        exp_out.mkdir()
        folder = Path(self.call("sprites.export", folder=str(exp_out), ids=[rnd["id"]], sizes=[variant["size"]])["folder"])
        for row, prow in zip(variant["frames"], prev["frames"]):
            c_img = np.asarray(Image.open(cached_first.parent / Path(row["path"]).name).convert("RGBA"))
            p_file = self.studio.dispatch("post.file", {"batch": prev["batch"], "name": prow["post"]})
            p_img = np.asarray(Image.open(p_file).convert("RGBA"))
            e_img = np.asarray(Image.open(folder / f"Spill-S/{variant['size']}/frames" / Path(row["path"]).name).convert("RGBA"))
            np.testing.assert_array_equal(c_img, p_img)
            np.testing.assert_array_equal(c_img, e_img)

        # Verify _write_cache_frame cleans up temporary files on error and concurrent save does not resurrect old cache.
        fail_dir = self.temp / "tmp-cleanup"
        fail_dir.mkdir()
        with self.assertRaises(ValueError):
            post._write_cache_frame(fail_dir / "out.png", np.zeros((4, 4, 3), np.uint8))  # wrong channel count -> fails
        self.assertEqual(list(fail_dir.glob("*.tmp")), [])

        first_digest = self.p.get("postprocess")["digest"]
        shutil.rmtree(self.root / "post-cache", ignore_errors=True)
        real_apply = post.apply_rows

        def racing_apply(p, render, rows, m, **kwargs):
            post.apply_rows = real_apply
            res = real_apply(p, render, rows, m, **kwargs)
            # Simulate a concurrent save() switching settings and pruning first_digest mid-build.
            self.enable(mapping={"lightness_weight": 2.4})
            return res

        post.apply_rows = racing_apply
        try:
            fresh = Path(post.cached_frame(self.p, variant["frames"][0]["path"]))
        finally:
            post.apply_rows = real_apply
        self.assertFalse((self.root / "post-cache" / first_digest).exists())
        self.assertTrue(fresh.is_file())
        self.assertTrue(fresh.is_relative_to(self.root / "post-cache" / self.p.get("postprocess")["digest"]))


class ModuleTests(unittest.TestCase):
    def test_engine_and_cli_stay_out_of_studio(self):
        root = Path(pp.__file__).parent
        allowed = set(sys.stdlib_module_names) | {"numpy", "PIL"}
        for name, local in (("engine.py", set()), ("cli.py", {"engine"})):
            for node in ast.walk(ast.parse((root / name).read_text())):
                if isinstance(node, ast.Import):
                    self.assertLessEqual({a.name.split(".")[0] for a in node.names}, allowed, name)
                elif isinstance(node, ast.ImportFrom) and node.level:
                    self.assertEqual(node.level, 1, name)
                    self.assertLessEqual({node.module} if node.module else {a.name for a in node.names}, local, name)
                elif isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module.split(".")[0], allowed, name)
        # The package defers its Studio adapter, so the command line loads no Studio module.
        code = ("import sys, rift_frame.studio.postprocess.cli; "
                "print(sorted(m for m in sys.modules if m.startswith('rift_frame.studio.')))")
        loaded = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                                env={**os.environ, "PYTHONPATH": str(Path(core.__file__).parents[1])}).stdout
        self.assertEqual(json.loads(loaded.replace("'", '"')), ["rift_frame.studio.postprocess",
                                                                "rift_frame.studio.postprocess.cli",
                                                                "rift_frame.studio.postprocess.engine"])

    def test_command_line_maps_frames_to_one_palette(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            frames, originals = [], []
            for i in range(2):
                original = character(offset=i * 4)
                originals.append(tmp / f"original-{i}.png")
                Image.fromarray(original, "RGBA").save(originals[-1])
                frames.append(tmp / f"frame-{i}.png")
                Image.fromarray(original, "RGBA").resize((64, 64), Image.Resampling.BOX).save(frames[-1])
            args = ["postprocess", *map(str, frames), "--output", str(tmp / "out"),
                    "--originals", *map(str, originals), "--crop", "0,0,256,256"]
            result = cli.execute(cli.parser().parse_args(args))
            out = tmp / "out"
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["frame-0.png", "frame-1.png", "palette.gpl",
                                                                    "palette.hex", "postprocess-profile.json"])
            palette = {"#" + line for line in (out / "palette.hex").read_text().split()}
            self.assertEqual(palette, set(result["colors"]))
            for frame in frames:
                a = np.asarray(Image.open(out / frame.name).convert("RGBA"))
                self.assertLessEqual({pp.hexc(c) for c in a[a[..., 3] > 0][:, :3]}, palette)
            self.assertTrue(close(palette, LIP))
            self.assertTrue(result["accent_protection"])
            self.assertEqual(pp.normalize(json.loads((out / "postprocess-profile.json").read_text())),
                             pp.normalize(pp.auto_profile()))
            with self.assertRaisesRegex(ValueError, "empty"):
                cli.execute(cli.parser().parse_args(args))
            with self.assertRaisesRegex(ValueError, "together"):
                cli.execute(cli.parser().parse_args(["postprocess", str(frames[0]), "--output", str(tmp / "o2"),
                                                     "--crop", "0,0,8,8"]))
            # A profile exported from Studio (wrapped) works as --profile, and nothing is written when input is bad.
            profile = pp.normalize({"name": "exported", "rules": [{"id": "r", "from": pp.hexc(LIP), "range": 4,
                                                                   "action": "merge", "to": "#123456"}]})
            post.Profiles.export_file(profile, tmp / "exported.json")
            result = post_cli.run(frames, tmp / "o3", profile=tmp / "exported.json")
            self.assertIn("#123456", result["colors"])
            self.assertEqual(json.loads((tmp / "o3" / "postprocess-profile.json").read_text(encoding="utf-8"))["name"],
                             "exported")
            upper = tmp / "upper"
            upper.mkdir()
            Image.open(frames[0]).save(upper / "FRAME-0.png")
            for kwargs, message in (({"originals": originals, "crop": "0,0,256,64"}, "square"),
                                    ({"originals": originals, "crop": "0,0,300,300"}, "inside"),
                                    ({"originals": [originals[0], tmp / "missing.png"], "crop": "0,0,256,256"}, "missing"),
                                    ({"frames": [frames[0], upper / "FRAME-0.png"]}, "unique")):
                with self.assertRaisesRegex((ValueError, OSError), message):
                    post_cli.run(kwargs.pop("frames", frames), tmp / "o4", **kwargs)
                self.assertFalse((tmp / "o4").exists())
            # Built-in preset names work directly with --profile on the CLI.
            for preset in ("crisp-pixel", "edge-pixel", "clean-key"):
                preset_out = tmp / f"out-{preset}"
                preset_args = ["postprocess", *map(str, frames), "--output", str(preset_out),
                               "--profile", preset, "--originals", *map(str, originals), "--crop", "0,0,256,256"]
                res = cli.execute(cli.parser().parse_args(preset_args))
                self.assertEqual(res["frames"], 2)
                self.assertEqual(json.loads((preset_out / "postprocess-profile.json").read_text(encoding="utf-8")),
                                 pp.builtin_profile(preset))
                pal = set(res["colors"])
                for frame in frames:
                    a = np.asarray(Image.open(preset_out / frame.name).convert("RGBA"))
                    self.assertLessEqual({pp.hexc(c) for c in a[a[..., 3] > 0][:, :3]}, pal)

    def test_desktop_allowlist_matches_the_worker_operations(self):
        host = (Path(__file__).parents[1] / "desktop" / "postprocess-host.cjs").read_text()
        listed = set(re.findall(r"'(post\.[a-z.]+)'", host[host.index("const ops"):host.index("];")]))
        # post.file and post.asset only come through the studio-asset:// protocol, never from the renderer.
        self.assertEqual(listed, (postprocess.GLOBAL_OPS | postprocess.PROJECT_OPS) - {"post.file"})


if __name__ == "__main__":
    unittest.main()
