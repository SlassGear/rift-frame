"""Middle and end pictures of special motions, from the card to the request of every H3 engine."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from PIL import Image

import support  # noqa: F401
from rift_frame import core, generation, reference, workflow
from rift_frame.studio import compare, contact_sheet, h3_api, keyframes, motion, references, runtime, shares
from rift_frame.studio.messages import Notice
from rift_frame.studio.postprocess import project as postprocess
from rift_frame.studio.worker import Studio

MODELS = {row["id"]: {"path": f"/models/{row['subdir']}/{row['id']}"} for row in runtime.setup.models()}


class KeyframeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="studio-keyframes-")
        self.addCleanup(folder.cleanup)
        self.temp = Path(folder.name).resolve()
        self.studio = Studio(self.temp / "home", online_library=False)
        self.addCleanup(self.studio.close)
        self.root = self.temp / "project"
        self.root.mkdir()
        self.p = self.studio.open(self.root, create=True, name="Keys")
        self.p.set("paused", True)
        ready = mock.patch.object(self.studio, "require_h3")
        ready.start()
        self.addCleanup(ready.stop)
        self.start = self.picture((160, 100, 320, 460))

    def picture(self, box, size=(512, 512), color=(40, 60, 160)):
        path = self.temp / f"{len(list(self.temp.glob('*.png')))}.png"
        image = Image.new("RGBA", size)
        image.paste((*color, 255), box)
        image.putpixel((box[0], box[1]), (len(path.name), len(self.p.items("image")), 7, 255))  # no two files alike
        image.save(path)
        return self.p.import_png(path)["id"]

    def card(self, action="custom", **fields):
        common = {k: v for k, v in motion.draft({"action": action, "direction": "S"}).items()
                  if k not in ("direction", "view_id", "prompt", "prompt_mode")}
        common.update(fields.pop("common", {}))
        return {"id": "r-" + "1" * 32, "name": "Slide", "directions": ["S"], "common": common, "loop": False, "overrides": {},
                "use_identity": True, "view_id": self.start, "prompt_layer": {"detailed_description": "蹲下后滑行。"}, **fields}

    def take(self, **fields):
        [spec] = motion.compile_node(self.p, motion.node(self.p, self.card(**fields)))
        return spec

    def keys(self, *middle, end=""):
        return {"middle": [{"image": id, "at": at} for id, at in middle], "end": end}

    def frozen(self, spec, name="take"):
        attempt = self.root / "runs" / name
        attempt.mkdir(parents=True)
        return attempt, runtime.freeze_inputs(self.root, attempt, spec)

    def notice(self, key, **fields):
        with self.assertRaises(Notice) as raised:
            self.take(**fields)
        self.assertEqual(raised.exception.key, key)

    def test_moments_are_even_or_a_share_of_the_clip(self):
        rows = lambda *ats: [{"image": "x", "at": at} for at in ats]  # noqa: E731
        self.assertEqual(keyframes.middle_frames(rows(None), 56), [28])
        self.assertEqual(keyframes.middle_frames(rows(None, None, None), 56), [14, 28, 41])
        self.assertEqual(keyframes.middle_frames(rows(25, 80), 56), [14, 44])
        self.assertEqual(keyframes.middle_frames(rows(1, 99), 22), [1, 20])  # never the first or the last frame
        for frames in runtime.FRAME_COUNTS:
            for count in range(1, 9):
                even = keyframes.middle_frames(rows(*[None] * count), frames)
                self.assertEqual(sorted(set(even)), even)

    def test_a_motion_without_direction_images_starts_from_its_own_picture(self):
        spec = self.take()
        self.assertEqual((spec["master"]["id"], spec["generation_reference"]["id"], spec["poses"]), (self.start, self.start, []))
        self.assertNotIn("end_reference", spec)
        self.notice("error.masterRequired", view_id="")
        opaque = self.temp / "opaque.png"
        Image.new("RGBA", (512, 512), "navy").save(opaque)
        self.notice("error.startTransparent", view_id=self.p.import_png(opaque)["id"])
        with self.assertRaises(ValueError):  # walk has a picture per direction instead
            motion.node(self.p, self.card("walk", view_id="", keyframes=self.keys(end=self.start)))
        # Its picture is measured for the first-frame hint too.
        shown = self.studio.dispatch("project.save", {"project": self.p.get("id"), "name": "Keys", "action_nodes": [self.card()]})
        self.assertEqual(shown["project"]["figure_sizes"][self.start], [160, 360])

    def test_pictures_on_the_same_sheet_keep_their_size_and_offset(self):
        crouch, jump = self.picture((160, 300, 320, 460)), self.picture((160, 40, 320, 400))
        spec = self.take(keyframes=self.keys((crouch, None), end=jump))
        attempt, frozen = self.frozen(spec)
        box = lambda path: reference.subject_bounds(Image.open(path))  # noqa: E731
        start, low, high = box(frozen["upload"]), box(frozen["poses"][28]), box(frozen["end"])
        scale = (start[3] - start[1]) / 360
        self.assertEqual(low[3], start[3])  # both stand on the same floor
        self.assertAlmostEqual(low[3] - low[1], 160 * scale, delta=1)
        self.assertAlmostEqual(start[3] - high[3], 60 * scale, delta=1)
        self.assertEqual((start[0], start[2]), (low[0], low[2]))
        self.assertEqual([spec["poses"][0]["placement"]["rule"], spec["end_reference"]["placement"]["rule"]], ["start"] * 2)
        # The untouched originals stay beside what was sent.
        self.assertEqual(core.digest(attempt / "poses/028.png"), spec["poses"][0]["sha256"])

    def test_the_whole_group_shrinks_when_one_picture_would_leave_the_canvas(self):
        large = {"allow_upscale": True}
        plain = self.take(common=large)["reference_layout"]["figure_height"]
        far = self.picture((160, 0, 512, 360))
        spec = self.take(keyframes=self.keys(end=far), common=large)
        self.assertLess(spec["reference_layout"]["figure_height"], plain)
        placed = spec["end_reference"]["placement"]
        self.assertTrue(keyframes.inside(placed, spec["reference_layout"]))

    def test_pictures_of_another_size_share_height_and_floor(self):
        other = self.picture((50, 10, 250, 610), size=(300, 700))
        spec = self.take(keyframes=self.keys((other, 40)))
        _, frozen = self.frozen(spec)
        start, middle = (reference.subject_bounds(Image.open(path)) for path in (frozen["upload"], frozen["poses"][22]))
        self.assertEqual((start[1], start[3]), (middle[1], middle[3]))
        self.assertEqual(spec["poses"][0]["placement"]["rule"], "figure")

    def test_a_small_or_wide_picture_of_another_size_leaves_the_rest_of_the_motion_alone(self):
        plain = self.take()["reference_layout"]["figure_height"]
        small, lying = self.picture((20, 20, 70, 140), size=(100, 160)), self.picture((10, 10, 610, 160), size=(620, 170))
        spec = self.take(keyframes=self.keys((small, 40), end=lying))
        self.assertEqual(spec["reference_layout"]["figure_height"], plain)
        self.assertEqual(spec["poses"][0]["placement"]["size"][1], plain)
        placed = spec["end_reference"]["placement"]
        self.assertTrue(keyframes.inside(placed, spec["reference_layout"]))
        self.assertLess(placed["size"][1], plain)

    def test_choices_that_cannot_work_are_named(self):
        a, b = self.picture((160, 200, 320, 460)), self.picture((160, 220, 320, 460))
        self.notice("keyframes.order", keyframes=self.keys((a, 60), (b, 40)))
        self.notice("keyframes.tooMany", keyframes=self.keys(*[(a, None)] * 9))
        self.p.set("identity", b)
        self.notice("h3.sameReference", keyframes=self.keys(end=b))
        with self.assertRaises(ValueError):
            motion.node(self.p, self.card(keyframes={"middle": [{"image": a, "at": 100}], "end": ""}))
        card = self.card(keyframes=self.keys(end=a))
        with mock.patch.object(motion, "motion_source", return_value={"kind": "skeleton", "ref": "x"}), \
                mock.patch.object(motion.reference_motion, "take_inputs", return_value=({}, 56)), \
                self.assertRaises(Notice) as raised:
            motion.compile_node(self.p, motion.node(self.p, card))
        self.assertEqual(raised.exception.key, "keyframes.motionSource")
        with self.assertRaises(Notice) as raised:
            self.p.set("action_nodes", [motion.node(self.p, card)])
            self.p.hide("image", [a])
        self.assertEqual(raised.exception.key, "error.imageInUse")

    def test_the_background_avoids_colors_only_a_keyframe_has(self):
        self.assertEqual(self.take()["background"], "#00ff00")
        glow = self.picture((160, 100, 320, 460), color=(30, 220, 40))
        self.assertEqual(self.take(keyframes=self.keys(end=glow))["background"], "#ff00ff")
        self.notice("error.chromaConflict", keyframes=self.keys(end=glow), common={"background": "#00ff00"})

    def test_the_prompt_names_the_end_picture_and_the_moments(self):
        middle, end = self.picture((160, 200, 320, 460)), self.picture((160, 240, 320, 460))
        text = self.take(keyframes=self.keys((middle, None), end=end))["final_prompt"]
        self.assertIn("第 1.17 秒", text)
        self.assertIn("过渡到 Picture 2", text)
        self.assertNotIn("接回", text)
        self.p.set("identity", self.picture((10, 10, 200, 460)))
        text = self.take(keyframes=self.keys(end=end), common={"anchor_end": False})["final_prompt"]
        self.assertIn("<Picture 3> ([Shot 1] last frame)", text)
        self.assertIn("<Picture 1> ([Shot 1] first frame)", text)
        shown = self.studio.dispatch("h3.previewPrompt", {"project": self.p.get("id"), "direction": "S",
                                                          "action": self.card(keyframes=self.keys((middle, 50), end=end))})
        self.assertEqual([row["frame"] for row in shown["keyframes"]["pictures"]], [28, 55])
        self.assertNotIn("issue", shown)

    def test_comfyui_gets_every_picture_at_its_moment(self):
        middle, end = self.picture((160, 200, 320, 460)), self.picture((160, 240, 320, 460))
        keys = self.keys((middle, None), end=end)
        attempt, frozen = self.frozen(self.take(keyframes=keys))
        runtime.equivalent_graph(attempt, self.take(keyframes=keys), frozen)
        graph = json.loads((attempt / "workflow.api.json").read_text("utf-8"))

        def loaded(link):
            return graph[graph[link[0]]["inputs"]["images"][0]]["inputs"]["image"]
        self.assertEqual(loaded(graph["6"]["inputs"]["first_frame"]), "master.png")
        self.assertEqual(loaded(graph["6"]["inputs"]["last_frame"]), "end-input.png")
        guides = lambda: {row["inputs"]["frame_idx"]: loaded(row["inputs"]["image"]) for row in graph.values()  # noqa: E731
                          if row["class_type"] == "MiniMaxH3AddGuide"}
        self.assertEqual(guides(), {28: "028-input.png"})
        # With the design sheet the text encoder also sees the end picture, and all three moments are pinned.
        self.p.set("identity", self.picture((10, 10, 200, 460)))
        spec = self.take(keyframes=keys)
        attempt, frozen = self.frozen(spec, "sheet")
        runtime.equivalent_graph(attempt, spec, frozen)
        graph = json.loads((attempt / "workflow.api.json").read_text("utf-8"))
        self.assertEqual(loaded(graph["6"]["inputs"]["ref_images.ref_image_2"]), "end-input.png")
        self.assertEqual(guides(), {0: "master.png", 28: "028-input.png", 55: "end-input.png"})

    def test_opening_in_comfyui_uploads_the_checked_pictures(self):
        middle, end = self.picture((160, 200, 320, 460)), self.picture((160, 240, 320, 460))
        spec = self.take(keyframes=self.keys((middle, None), end=end))
        [id] = self.p.enqueue([("h3", spec, None)])
        attempt = self.p.owned("runs", id)
        attempt.mkdir(parents=True, exist_ok=True)
        frozen = runtime.freeze_inputs(self.root, attempt, spec)
        runtime.equivalent_graph(attempt, spec, frozen)
        core.write_json(attempt / "job.json", dict(
            master_sha256=spec["generation_reference"]["sha256"], prompt_sha256=core.digest(attempt / "prompt.txt"),
            direction_input_sha256=core.digest(frozen["upload"]), **keyframes.sent_digests(frozen)))
        sent = []
        with mock.patch.object(self.studio, "runtime") as engine, mock.patch.object(workflow, "api_to_ui", return_value={}), \
                mock.patch.object(generation, "request", return_value={}), \
                mock.patch.object(generation, "upload", side_effect=lambda url, path, name: sent.append(Path(path).name) or name):
            engine.ensure.return_value = {"url": "http://127.0.0.1:1"}
            self.studio.native(self.p, id)
            self.assertEqual(sent, ["direction-input.png", "028-input.png", "end-input.png"])
            shown = self.studio.dispatch("h3.details", {"project": self.p.get("id"), "job": id})
            self.assertEqual([row["frame"] for row in shown["keyframe_inputs"]], [28, 55])
            (attempt / "end-input.png").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                self.studio.native(self.p, id)

    def test_tela_gets_the_same_pictures(self):
        self.p.set("identity", self.picture((10, 10, 200, 460)))
        middle, end = self.picture((160, 200, 320, 460)), self.picture((160, 240, 320, 460))
        spec = self.take(keyframes=self.keys((middle, None), end=end))
        attempt, frozen = self.frozen(spec)
        pack = mock.Mock(version="1")
        pack.engine.return_value, pack.tools_dir.return_value = (self.temp, None), None
        request = runtime.tela_request(attempt, spec, frozen, pack, dict(engine="tela", vram_budget="auto"), MODELS)
        names = [Path(path).name for path in request["sheets"]]
        self.assertEqual(names, ["tela-reference.png", "identity.png", "tela-end.png", "tela-pose-028.png"])
        self.assertIn("prompt-refs=s0,s1,s2", request["options"])
        self.assertIn("pins=none,none,none,28", request["options"])
        self.assertIn(f"last-frame={attempt / 'tela-end.png'}", request["options"])

    def test_hosted_services_take_an_end_picture_or_say_so(self):
        middle, end = self.picture((160, 200, 320, 460)), self.picture((160, 240, 320, 460))
        ends, both = self.take(keyframes=self.keys(end=end)), self.take(keyframes=self.keys((middle, None), end=end))
        self.assertIsNone(h3_api.unsupported("minimax", ends))
        self.assertEqual(h3_api.unsupported("minimax", both), "poses")
        self.assertEqual(h3_api.unsupported("modelscope", ends), "end_reference")
        self.assertIsNone(h3_api.unsupported("custom", ends))
        service = h3_api.PROVIDERS["minimax"]
        body = service.body(ends["settings"], "x", 4, 1, [service.picture("k", data, {}, None) for data in (b"one", b"two")])
        urls = [row["image_url"]["url"] for row in body["content"][1:]]
        self.assertEqual(len(set(urls)), 2)
        self.assertNotIn(urls[1].partition(",")[2], json.dumps(h3_api.request_record(body, [b"one", b"two"])))

    def test_a_take_becomes_the_same_card_again(self):
        middle, end = self.picture((160, 200, 320, 460)), self.picture((160, 240, 320, 460))
        for keys in (self.keys((middle, None), end=end), self.keys((middle, 37), (end, 80)), self.keys(end=end)):
            recipe = motion.from_take(self.p, self.take(keyframes=keys))
            self.assertEqual((recipe["keyframes"], recipe["omitted_guides"], recipe["legacy_prompt"]), (keys, 0, ""))
        self.assertNotIn("keyframes", motion.from_take(self.p, self.take()))
        # Pose guides of old projects have no place on the card and are still reported.
        old = self.take()
        old["poses"] = [{"frame": 10, "path": "x", "sha256": "0"}]
        self.assertEqual(motion.from_take(self.p, old)["omitted_guides"], 1)

    def test_a_waiting_task_is_outdated_once_its_keyframes_change(self):
        middle, end = self.picture((160, 200, 320, 460)), self.picture((160, 240, 320, 460))
        node = motion.node(self.p, self.card(keyframes=self.keys((middle, None))))
        self.p.set("action_nodes", [node])
        [id] = self.p.enqueue([("h3", *motion.compile_node(self.p, node), None)])
        self.assertFalse(self.p.task_statuses([id])[0]["outdated"])
        self.p.set("action_nodes", [{**node, "keyframes": self.keys((end, None))}])
        self.assertTrue(self.p.task_statuses([id])[0]["outdated"])

    def test_replacing_a_template_character_takes_its_keyframes_along(self):
        node = {**self.card(), "keyframes": self.keys(("a", 20), ("b", None), end="a")}
        self.assertEqual(references.follow_project(node)["keyframes"], node["keyframes"])  # only a new character does this
        self.assertEqual(keyframes.without(node, {"a"})["keyframes"], self.keys(("b", None)))
        self.assertNotIn("keyframes", keyframes.without(node, {"a", "b"}))

    def test_a_shared_clip_brings_its_keyframes(self):
        end = self.picture((160, 240, 320, 460))
        spec = self.take(keyframes=self.keys(end=end))
        recipe = shares.freeze_recipe(spec, spec["final_prompt"])
        files = shares.result_files(self.root, {"renders": [], "sources": [
            {"frames": [], "provenance": {"shared_recipe": recipe, "keyframes": keyframes.summary(spec)}}]})
        self.assertEqual(files[spec["end_reference"]["path"]], spec["end_reference"]["sha256"])
        self.assertEqual(motion.from_take(self.p, recipe)["keyframes"], self.keys(end=end))

    def test_comparing_lists_only_what_differs(self):
        end = self.picture((160, 240, 320, 460))
        ids = []
        for fields in ({}, {"keyframes": self.keys(end=end), "common": {"steps": 20}}):
            [id] = self.p.enqueue([("h3", self.take(**fields), None)])
            self.p.put("source", {"label": "Slide", "direction": "S", "frames": [], "provenance": {}}, id)
            ids.append(id)
        found = compare.versions(self.p, "source", ids)
        self.assertEqual(set(found["differs"]), {"steps", "end", "prompt"})
        self.assertEqual([row["values"]["steps"] for row in found["versions"]], [40, 20])
        for wrong in (ids[:1], [ids[0]] * 2):
            with self.assertRaises(Notice):
                compare.versions(self.p, "source", wrong)

    def test_a_clip_matted_elsewhere_is_compared_by_the_take_it_came_from(self):
        [id] = self.p.enqueue([("h3", self.take(), None)])
        row = {"label": "Slide", "direction": "S", "frames": []}
        self.p.put("source", {**row, "provenance": {}}, id)
        copy = self.p.put("source", {**row, "provenance": {"provider": "external-matte", "derived_from": id}})
        self.assertEqual(compare.versions(self.p, "source", [id, copy if isinstance(copy, str) else copy["id"]])["differs"], [])

    def test_the_palette_is_read_from_the_start_pictures_when_there_are_no_direction_images(self):
        self.p.set("action_nodes", [self.card()])
        self.assertEqual(postprocess.default_samples(self.p), [self.p.artifact(self.start, "image")["path"]])

    def test_versions_play_by_the_clock(self):
        frame = contact_sheet.frame_at
        self.assertEqual([frame([.1] * 4, t, loop=True) for t in (0, .05, .1, .35, .4, .55)], [0, 0, 1, 3, 0, 1])
        self.assertEqual(frame([.1] * 4, .9, loop=False), 3)


if __name__ == "__main__":
    unittest.main()
