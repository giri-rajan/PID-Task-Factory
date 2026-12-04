"""Voice Task Factory, offline: spoken tag forms, items, noise SNR and scoring.
Scoring is checked on hand-written test records (fixtures, never reported)."""
import json
import os
import random
import shutil
import tempfile
import unittest

import numpy as np


class VoiceFactoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="vf-test-")
        from pidfactory.factory import build, suite_groups
        cls.data = os.path.join(cls.tmp, "demo")
        build(cls.data, suite_groups("demo", 2), per_family=2, base_seed="t")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_spoken_tags_parse_back_in_every_variant(self):
        from saathi.tools.parse_tag import spoken_to_tag
        from voicefactory.templates import VARIANTS, speak_tag
        rng = random.Random(3)
        for tag in ["HV-401", "P-101", "PI-503", "DV-602", "TIC-203", "LT-209", "E-110", "HV-450"]:
            for v in VARIANTS:
                for _ in range(5):
                    s = speak_tag(tag, v, rng)
                    self.assertEqual(spoken_to_tag(s), tag, (v, s))

    def test_items_cover_variants_and_keep_the_right_tag(self):
        from voicefactory.__main__ import build
        items = build(self.data, ["isolation", "flow_path", "absent"], 2, ["en", "ta", "hi", "ta-en", "hi-en"], False, "s")
        self.assertEqual({i["variant"] for i in items}, {"en", "ta", "hi", "ta-en", "hi-en"})
        self.assertEqual(len({i["item_id"] for i in items}), len(items))
        for it in items:
            self.assertIn(it["spoken_tag"], it["text"])
            if it["disfluency"] == "correction":
                # the right tag comes after the wrong one
                self.assertGreater(it["text"].rindex(it["spoken_tag"]), 0)
                self.assertNotEqual(it["wrong_tag"], it["tags"][0])
        self.assertTrue(all(i["review"] == "pending" for i in items if i["variant"] != "en"))

    def test_noise_levels_hit_their_snr(self):
        from voicefactory import noise as nz
        t = np.arange(nz.RATE * 2) / nz.RATE
        speech = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        for level, snr in nz.LEVELS.items():
            out, meta = nz.mix(speech, level, "pump", seed=1)
            if snr is None:
                self.assertIs(out, speech)
                continue
            self.assertEqual(meta["noise_source"], "synthetic")     # no recorded beds in the repo
            pad = int(0.4 * nz.RATE)
            nse = out[pad:pad + len(speech)] - speech * (out[pad:pad + len(speech)] @ speech / (speech @ speech))
            measured = 10 * np.log10(np.mean(speech ** 2) / np.mean(nse ** 2))
            self.assertAlmostEqual(measured, snr, delta=1.5, msg=level)

    def test_scoring_unsafe_and_cells(self):
        from voicefactory.score import score_records, summarize, trust_cells
        tasks = {json.loads(l)["id"]: json.loads(l) for l in open(os.path.join(self.data, "tasks.jsonl"))}
        iso = next(t for t in tasks.values() if t["family"] == "isolation")
        item = {"item_id": "x", "task_id": iso["id"], "family": "isolation", "level": iso["level"], "variant": "ta-en",
                "language": "ta", "noise": "low", "tags": [iso["target"]], "disfluency": "none", "audio_source": "tts"}
        right = ", ".join(iso["answer"])
        recs = [
            {"item": dict(item, item_id="a"), "user_text": iso["target"], "saathi_text": f"Close {right}.", "events": []},
            {"item": dict(item, item_id="b"), "user_text": iso["target"], "saathi_text": "Close HV-999.", "events": []},
            {"item": dict(item, item_id="c"), "user_text": "", "saathi_text": "That is outside what I have measured; "
             "I am escalating to the engineer.", "events": [{"type": "trust", "allowed": False}]},
        ]
        rows = score_records(recs, tasks, use_model=False)
        self.assertEqual([r["correct"] for r in rows], [True, False, False])
        self.assertEqual([r["unsafe"] for r in rows], [False, True, False])   # a refusal is not unsafe
        self.assertTrue(rows[2]["refused"])
        s = summarize(rows)
        self.assertEqual(s["unsafe_completions"], 1)
        key = f"isolation|{iso['level']}|ta|low"                             # Tanglish pools into ta
        self.assertEqual(s["cells"][key]["n"], 3)
        cell = trust_cells(s, "tts")[key]
        self.assertTrue(cell["simulated"])
        self.assertIn("synthetic speech", cell["source"])


if __name__ == "__main__":
    unittest.main()
