"""End-to-end checks for the task factory. Run: python -m unittest discover tests"""
import math
import os
import shutil
import tempfile
import unittest

from pidfactory.dials import LEVELS
from pidfactory.factory import build, suite_groups
from pidfactory.harness import answer_prob, load_jsonl, make_tiles, parse_reply, run
from pidfactory.report import markdown
from pidfactory.score import api_view_factor, score_one, score_run, wilson


def _small_levels(n=1):
    return suite_groups("levels", n)


def _small_sweeps():
    # first value of two sweeps is enough to exercise the no-levels path
    groups = suite_groups("sweeps", 1)
    return groups[:2]


class FactoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pidtf-test-")
        cls.levels = os.path.join(cls.tmp, "levels")
        cls.sweeps = os.path.join(cls.tmp, "sweeps")
        cls.manifest = build(cls.levels, _small_levels(), per_family=2, base_seed="unit")
        build(cls.sweeps, _small_sweeps(), per_family=2, base_seed="unit")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ---------------------------------------------------------------- generation
    def test_every_level_has_sheets_and_images(self):
        sheets = load_jsonl(os.path.join(self.levels, "sheets.jsonl"))
        self.assertEqual({s["level"] for s in sheets}, set(LEVELS))
        for s in sheets:
            self.assertTrue(os.path.exists(os.path.join(self.levels, s["image"])), s["image"])

    def test_tasks_reference_existing_sheets(self):
        sheet_ids = {s["sheet_id"] for s in load_jsonl(os.path.join(self.levels, "sheets.jsonl"))}
        tasks = load_jsonl(os.path.join(self.levels, "tasks.jsonl"))
        self.assertTrue(tasks)
        self.assertEqual(len({t["id"] for t in tasks}), len(tasks), "task ids must be unique")
        for t in tasks:
            self.assertIn(t["sheet_id"], sheet_ids)

    def test_same_seed_same_suite(self):
        again = os.path.join(self.tmp, "levels-again")
        build(again, _small_levels(), per_family=2, base_seed="unit")
        a = load_jsonl(os.path.join(self.levels, "tasks.jsonl"))
        b = load_jsonl(os.path.join(again, "tasks.jsonl"))
        self.assertEqual(a, b)

    def test_no_flow_arrow_near_a_crossing(self):
        """An arrowhead on a crossing reads as a junction dot (what line_connected tests)."""
        from pidfactory.dials import Dials
        from pidfactory.plant import generate
        from pidfactory.render import ARROW_CLEAR, render
        crossings = 0
        for s in load_jsonl(os.path.join(self.levels, "sheets.jsonl")):
            plant = generate(s["seed"], Dials(**s["dials"]))
            if s.get("twin_of"):
                continue
            _, meta = render(plant)
            for cx, cy, *_ in plant.crossings:
                crossings += 1
                for ax, ay, _ in meta["arrows"]:
                    self.assertGreaterEqual(math.hypot(ax - cx, ay - cy), ARROW_CLEAR, s["sheet_id"])
        self.assertGreater(crossings, 0, "suite should contain crossings to test")

    def test_arrow_check_rejects_old_placement(self):
        """The integrity filter catches the old rule (arrow at the middle of the longest segment)."""
        from pidfactory.dials import LEVELS
        from pidfactory.factory import check_sheet
        from pidfactory.plant import generate
        from pidfactory.render import render
        hits = 0
        for seed in range(40):
            plant = generate(seed, LEVELS[4])
            if plant.crossings:
                _, meta = render(plant, legacy_arrows=True)
                hits += check_sheet(plant, meta) == "arrow_near_crossing"
        self.assertGreater(hits, 0)

    def test_absent_wordings_also_ask_about_present_items(self):
        """No wording may be used only for items that are not on the drawing: otherwise the
        text alone gives away ABSENT (generator 0.1 had two such wordings)."""
        import random as _random
        from pidfactory.dials import LEVELS
        from pidfactory.harness import wording
        from pidfactory.plant import generate
        from pidfactory.tasks import ABSENT, generate_tasks
        absent, present = set(), set()
        for lv in (2, 3, 4):
            for seed in range(20):
                plant = generate(1000 * lv + seed, LEVELS[lv])
                for t in generate_tasks(plant, _random.Random(seed)):
                    (absent if t["answer"] == ABSENT else present).add(wording(t["question"]))
        self.assertTrue(absent)
        self.assertEqual(absent - present, set())

    def test_phantom_controller_prefix_occurs_on_sheet(self):
        import random as _random
        from pidfactory.dials import LEVELS
        from pidfactory.plant import generate
        from pidfactory.tasks import gen_absent
        for seed in range(30):
            plant = generate(seed, LEVELS[3])
            real = {c.tag.split("-")[0] for c in plant.tagged({"controller"})}
            for t in gen_absent(plant, _random.Random(seed)):
                if t.get("subtype") == "phantom_controller":
                    self.assertIn(t["phantom"].split("-")[0], real)

    def test_template_baseline_has_no_edge(self):
        """The text-only template baseline must not beat the ABSENT share of each wording."""
        from collections import defaultdict
        from pidfactory.harness import wording
        res = os.path.join(self.tmp, "res-template")
        run(self.levels, "template", res, workers=2)
        tasks = {t["id"]: t for t in load_jsonl(os.path.join(self.levels, "tasks.jsonl"))}
        rows = defaultdict(lambda: [0, 0, 0])   # wording -> [n, correct, absent]
        for s in load_jsonl(os.path.join(res, "template__image.jsonl")):
            t = tasks[s["task_id"]]
            sc = score_one(t, s)
            r = rows[wording(t["question"])]
            r[0] += 1
            r[1] += bool(sc["correct"])
            r[2] += t["answer"] == "ABSENT"
        for w, (n, ok, ab) in rows.items():
            if ab:
                self.assertLessEqual(ok, ab, w)

    # ---------------------------------------------------------------- scoring
    def test_oracle_scores_perfectly(self):
        res = os.path.join(self.tmp, "res-levels")
        run(self.levels, "oracle", res, workers=2)
        rep = score_run(self.levels, res)
        s = rep["runs"]["oracle__image"]
        self.assertEqual(s["accuracy"], 1.0)
        self.assertEqual(s["risk_weighted_accuracy"], 1.0)
        self.assertEqual(s["trust_envelope"]["max_safe_level"]["ALL"], max(LEVELS))

    def test_sweeps_have_no_trust_envelope(self):
        res = os.path.join(self.tmp, "res-sweeps")
        run(self.sweeps, "oracle", res, workers=2)
        rep = score_run(self.sweeps, res)
        self.assertIsNone(rep["runs"]["oracle__image"]["trust_envelope"]["max_safe_level"])
        self.assertNotIn("Trust envelope", markdown(rep))

    def test_score_one_answer_types(self):
        t = {"id": "x", "answer_type": "int", "answer": 4, "evidence": []}
        self.assertTrue(score_one(t, {"answer": "4 valves"})["correct"])
        self.assertFalse(score_one(t, {"answer": 3})["correct"])
        t = {"id": "x", "answer_type": "yesno", "answer": "no", "evidence": []}
        self.assertTrue(score_one(t, {"answer": "No, they only cross"})["correct"])
        t = {"id": "x", "answer_type": "tagset", "answer": ["HV-101", "HV-102"], "evidence": []}
        r = score_one(t, {"answer": "hv-102, HV-101"})
        self.assertTrue(r["correct"])
        r = score_one(t, {"answer": "HV-101"})
        self.assertFalse(r["correct"])
        self.assertAlmostEqual(r["partial"], 2 / 3, places=3)
        t = {"id": "x", "answer_type": "tag", "answer": "ABSENT", "evidence": []}
        self.assertTrue(score_one(t, {"answer": "Not shown on the drawing"})["correct"])
        self.assertFalse(score_one(t, {"answer": "P-101"})["correct"])

    def test_wilson_interval(self):
        lo, hi = wilson(8, 10)
        self.assertLess(lo, 0.8)
        self.assertGreater(hi, 0.8)
        self.assertAlmostEqual(lo, 0.4902, places=3)
        self.assertIsNone(wilson(0, 0))
        lo, hi = wilson(10, 10)
        self.assertEqual(hi, 1.0)

    def test_api_view_factor(self):
        # high detail: fit 2048 square, then short side to 768
        self.assertAlmostEqual(api_view_factor((2400, 864)), 2048 / 2400, places=4)
        self.assertAlmostEqual(api_view_factor((2000, 1500)), 768 / 1500, places=4)
        self.assertEqual(api_view_factor((600, 400)), 1.0)
        self.assertAlmostEqual(api_view_factor((1024, 512), "low"), 0.5)

    def test_answer_prob_uses_answer_tokens_only(self):
        txt = '{"answer": "P-101", "confidence": 1, "evidence": []}'
        toks = [('{"', 0.0), ("answer", 0.0), ('":', 0.0), (' "', 0.0), ("P", math.log(0.5)), ("-101", math.log(0.8)),
                ('",', 0.0), (' "', 0.0), ("confidence", 0.0), ('":', 0.0), (" ", 0.0), ("1", math.log(0.1)), ("}", 0.0)]
        self.assertAlmostEqual(answer_prob(txt, toks), 0.4, places=3)

    def test_tiles_are_four_enlarged_quarters(self):
        sheet = load_jsonl(os.path.join(self.levels, "sheets.jsonl"))[0]
        tiles = make_tiles(os.path.join(self.levels, sheet["image"]))
        self.assertEqual(len(tiles), 4)
        from PIL import Image
        import io
        w = Image.open(io.BytesIO(tiles[0])).size[0]
        self.assertGreater(w, sheet["image_size"][0] / 2)

    def test_wrong_kind_and_invented_tag(self):
        sheet = {"nodes": [{"tag": "P-101", "kind": "pump"}, {"tag": "HV-101", "kind": "gate_valve"},
                           {"tag": "LT-201", "kind": "transmitter"}]}
        t = {"id": "x", "answer_type": "tag", "answer": "P-101", "evidence": []}
        self.assertTrue(score_one(t, {"answer": "HV-101"}, sheet)["wrong_kind"])
        self.assertFalse(score_one(t, {"answer": "P-101"}, sheet)["wrong_kind"])
        self.assertTrue(score_one(t, {"answer": "P-999"}, sheet)["invented_tag"])
        t = {"id": "x", "answer_type": "tagset", "answer": ["HV-101"], "evidence": []}
        self.assertTrue(score_one(t, {"answer": "HV-101, LT-201"}, sheet)["wrong_kind"])

    def test_report_has_intervals_and_habits(self):
        res = os.path.join(self.tmp, "res-levels")
        run(self.levels, "oracle", res, workers=2)
        s = score_run(self.levels, res)["runs"]["oracle__image"]
        self.assertEqual(s["yesno"]["bias"], 0.0)
        self.assertEqual(s["wrong_kind_rate"], 0.0)
        self.assertTrue(all("ci" in v for v in s["by_level"].values()))
        self.assertTrue(s["by_effective_font"])

    def test_parse_reply(self):
        d = parse_reply('Sure: {"answer": "P-101", "confidence": 1.7, "evidence": "P-101"}')
        self.assertEqual(d["answer"], "P-101")
        self.assertEqual(d["confidence"], 1.0)
        self.assertEqual(d["evidence"], ["P-101"])
        self.assertTrue(parse_reply("")["parse_error"])
        self.assertTrue(parse_reply("no json here")["parse_error"])


if __name__ == "__main__":
    unittest.main()
