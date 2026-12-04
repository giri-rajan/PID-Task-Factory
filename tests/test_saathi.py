"""Saathi: graph rebuild, spoken tags, the isolation workflow and every safety rule.
Runs offline (local store, no Google calls)."""
import json
import os
import shutil
import tempfile
import unittest

from pidfactory.plant import Plant, generate
from pidfactory.dials import LEVELS
from pidfactory.tasks import isolation_set


def _fresh_store():
    from saathi.store import LocalStore, set_store
    d = tempfile.mkdtemp(prefix="saathi-test-")
    set_store(LocalStore(d))
    return d


class SaathiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="saathi-data-")
        from pidfactory.factory import build, suite_groups
        build(os.path.join(cls.tmp, "demo"), suite_groups("demo", 2), per_family=2, base_seed="t")
        cls.data = os.path.join(cls.tmp, "demo")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        from saathi import agent_tools as A, config
        self.store_dir = _fresh_store()
        A._local_state.clear()
        self.trust = os.path.join(self.store_dir, "trust.json")
        cells = {f"isolation|{lv}|en|quiet": {"n": 60, "accuracy": 0.98, "ci": [0.92, 1.0]} for lv in (2, 3, 4)}
        with open(self.trust, "w") as f:
            json.dump({"cells": cells}, f)
        config.TRUST_TABLE = self.trust
        config.LOCAL_DIR = self.store_dir            # no demo placeholder cells from a developer's .saathi/
        from saathi import events
        events._last_user.clear()
        events._pending_ctx.clear()

    def tearDown(self):
        shutil.rmtree(self.store_dir, ignore_errors=True)

    # ---------------------------------------------------------------- helpers
    def _sheet_with_pump(self):
        from saathi import drawings
        for l in open(os.path.join(self.data, "sheets.jsonl")):
            r = json.loads(l)
            if r["sheet_id"].endswith("-twin"):
                continue
            p = Plant.from_record(r)
            for n in p.tagged({"pump"}):
                if isolation_set(p, n.id) and any(m.kind == "drain_valve" for m in p.nodes.values()):
                    drawings.register(r["sheet_id"], data_dir=self.data, title="PID-T")
                    return r["sheet_id"], n.tag
        self.fail("no demo sheet with an isolatable pump")

    def _say(self, text):
        from saathi import events
        events.set_user_words("s1", text)

    def _start(self):
        from saathi import agent_tools as A
        sid, tag = self._sheet_with_pump()
        A._local_state.update(operator="op1", session_id="s1", sheet_id=sid)
        r = A.start_isolation(tag.replace("-", " "), "seal replacement")
        self.assertEqual(r["state"], "located", r)
        return sid, tag

    def _to_draft(self):
        from saathi import agent_tools as A
        sid, tag = self._start()
        self.assertEqual(A.trace_isolation()["state"], "boundary_traced")
        self._say("pump is stopped and locked")
        self.assertEqual(A.check_isolation_rules(operator_says_stopped=True)["state"], "rules_checked")
        A.prepare_read_back()
        self._say("confirm")
        self.assertTrue(A.confirm_action()["confirmed"])
        r = A.create_permit_draft()
        self.assertEqual(r["status"], "pending_approval", r)
        return sid, tag, r["permit_id"]

    # ---------------------------------------------------------------- graph
    def test_from_record_round_trip(self):
        from pidfactory.factory import sheet_record
        p = generate(7, LEVELS[4])
        q = Plant.from_record(sheet_record(p, "x", {}))
        self.assertEqual(p.structure_hash(), q.structure_hash())
        for n in p.tagged({"pump", "tank", "vessel", "exchanger"}):
            self.assertEqual(isolation_set(p, n.id), isolation_set(q, n.id))

    def test_isolation_matches_every_task(self):
        tasks = [json.loads(l) for l in open(os.path.join(self.data, "tasks.jsonl"))]
        sheets = {json.loads(l)["sheet_id"]: json.loads(l) for l in open(os.path.join(self.data, "sheets.jsonl"))}
        n = 0
        for t in tasks:
            if t["family"] == "isolation":
                p = Plant.from_record(sheets[t["sheet_id"]])
                self.assertEqual(sorted(isolation_set(p, p.by_tag(t["target"]).id)), t["answer"])
                n += 1
        self.assertGreater(n, 0)

    def test_drains_leave_old_sheets_unchanged(self):
        a = generate(11, LEVELS[3])
        b = generate(11, LEVELS[3].with_(drain_prob=0.0))
        self.assertEqual(a.structure_hash(), b.structure_hash())
        c = generate(11, LEVELS[3].with_(drain_prob=1.0))
        self.assertTrue(any(n.kind == "drain_valve" for n in c.nodes.values()))

    # ---------------------------------------------------------------- spoken tags
    def test_parse_tag_languages(self):
        from saathi.tools.parse_tag import spoken_to_tag
        for s in ["pee nooru onnu", "P ek sau ek", "பி நூற்று ஒன்று", "पी एक सौ एक", "P one-oh-one",
                  "P one zero one", "p101", "P one hundred and one"]:
            self.assertEqual(spoken_to_tag(s), "P-101", s)
        self.assertEqual(spoken_to_tag("aitch vee four oh four"), "HV-404")
        self.assertEqual(spoken_to_tag("HV naanooru naalu"), "HV-404")
        self.assertEqual(spoken_to_tag("एच वी चार सौ सात"), "HV-407")

    def test_parse_tag_near_miss_asks(self):
        from saathi.tools.parse_tag import parse_tag
        r = parse_tag("P one one zero", ["P-101", "P-102"])
        self.assertIsNone(r["accept"])
        self.assertTrue(r["needs_confirmation"])
        self.assertEqual(r["candidates"][0]["tag"], "P-101")
        r = parse_tag("P one oh one", ["P-101", "P-110"], asr_confidence=0.5)
        self.assertTrue(r["needs_confirmation"])

    # ---------------------------------------------------------------- safety rules
    def test_rule1_no_write_without_confirm(self):
        from saathi import agent_tools as A
        self._start()
        A.trace_isolation()
        self._say("stopped")
        A.check_isolation_rules(operator_says_stopped=True)
        self.assertEqual(A.create_permit_draft()["error"], "not_now")   # read-back step not reached
        A.prepare_read_back()
        self.assertEqual(A.create_permit_draft()["blocked"], "read_back_required")
        for words in ["", "okay", "hmm", "no", "don't confirm", "confirm illa"]:
            self._say(words)
            self.assertFalse(A.confirm_action()["confirmed"], words)
            A.prepare_read_back()
        self.assertIn("blocked", A.create_permit_draft())
        # the model cannot consent for the operator: only the gateway's transcript counts
        A._local_state["last_user_transcript"] = "confirm"
        self._say("what?")
        self.assertFalse(A.confirm_action()["confirmed"])

    def test_confirm_in_tamil_and_hindi(self):
        from saathi.safety import heard_cancel, heard_confirm
        for w in ["confirm", "கன்ஃபர்ம்", "உறுதி", "पुष्टि करें", "haan confirm karo", "confirm pannunga"]:
            self.assertTrue(heard_confirm(w), w)
        for w in ["cancel", "வேண்டாம்", "नहीं", "illa", "stop"]:
            self.assertFalse(heard_confirm(w), w)
            self.assertTrue(heard_cancel(w), w)

    def test_rule2_no_approve_tool(self):
        from saathi import agent_tools as A
        from saathi.agents import build_live_agent, root_agent
        names = {getattr(f, "__name__", "") for f in A.ALL_TOOLS}
        self.assertFalse([n for n in names if "approve" in n or "decide" in n])

        def walk(a):
            yield a
            for s in a.sub_agents:
                yield from walk(s)
        for agent in list(walk(root_agent)) + [build_live_agent()]:
            for t in agent.tools:
                self.assertNotIn("approve", t.name)
                self.assertNotIn("decide", t.name)
        from saathi.actions import ActionError, decide_permit
        _, _, pid = self._to_draft()
        with self.assertRaises(ActionError):
            decide_permit(pid, "approve", "op2", "operator")
        with self.assertRaises(ActionError):
            decide_permit(pid, "approve", "op1", "issuer")   # requester cannot approve own

    def test_rule3_complete_needs_zero(self):
        from saathi import agent_tools as A
        from saathi.actions import decide_permit
        _, tag, pid = self._to_draft()
        self.assertIn("error", A.record_valve_step("HV-999"))   # before approval
        decide_permit(pid, "approve", "issuer1", "issuer")
        st = A.get_state()
        self.assertEqual(A.complete_isolation()["error"], "not_now")
        for s in st["steps"]:
            state = "closed_locked" if s["action"] == "close_lock" else "open"
            A.record_valve_step(s["tag"], state)
            self._say("confirm")
            A.confirm_action()
            r = A.record_valve_step(s["tag"], state)
            self.assertEqual(r["tag"], s["tag"], r)
        self.assertEqual(A.complete_isolation()["error"], "not_now")
        v = A.get_state()["plan"]["verify_zero"]["tag"]
        self.assertEqual(A.record_zero_energy("PI-999", 0, "bar")["blocked"], "read_back_required")
        self._say("confirm")
        A.confirm_action()
        self.assertEqual(A.record_zero_energy("PI-999", 0, "bar")["error"], "wrong_instrument")
        A.record_zero_energy(v, 0, "bar")
        self._say("confirm")
        A.confirm_action()
        self.assertTrue(A.record_zero_energy(v, 0, "bar")["zero"])
        A.complete_isolation()
        self._say("confirm")
        A.confirm_action()
        self.assertTrue(A.complete_isolation()["complete"])

    def test_rule4_outside_envelope_escalates(self):
        from saathi import agent_tools as A
        self._start()
        A._local_state["language"] = "hi"           # no Hindi cell measured
        r = A.trace_isolation()
        self.assertTrue(r["refused"])
        self.assertEqual(r["state"], "escalated")
        self.assertTrue(A.isolation_preview("P-101")["refused"])

    def test_demo_placeholders_never_override_measured(self):
        from saathi import agent_tools as A
        from saathi.__main__ import demo_envelope
        from saathi.tools.trust import demo_table_path
        demo_envelope(demo_table_path())
        sid, _ = self._start()
        A._local_state["language"] = "ta"            # only the placeholder covers Tamil
        r = A.trust_check("isolation")
        self.assertEqual(r["status"], "inside")
        self.assertTrue(r["simulated"])
        A._local_state["language"] = "en"            # measured cell wins over the placeholder
        r = A.trust_check("isolation")
        self.assertFalse(r["simulated"])
        self.assertEqual(r["measured"]["n"], 60)

    def test_issuer_decision_reaches_operator_session_from_chat(self):
        from saathi import chat, events
        from saathi.store import get_store
        _, _, pid = self._to_draft()
        get_store().put("users", "issuer1@plant", {"id": "issuer1@plant", "role": "issuer"})
        seen = []
        events.subscribe("s1", seen.append)
        try:
            r = chat.handle_event({"commonEventObject": {"invokedFunction": "approve_permit",
                                                         "parameters": {"permit_id": pid}},
                                   "user": {"email": "issuer1@plant"}})
        finally:
            events.unsubscribe("s1", seen.append)
        self.assertIn("approved", r["text"])
        kinds = {(e["type"], e.get("step") or e.get("status")) for e in seen}
        self.assertIn(("timeline", "approved"), kinds)
        self.assertIn(("permit_decided", "approved"), kinds)

    def test_approver_timeout_goes_to_backup(self):
        from saathi import config
        from saathi.reminders import sweep
        from saathi.store import get_store, now
        _, _, pid = self._to_draft()
        get_store().put("users", "issuer2", {"id": "issuer2", "role": "issuer", "backup": True})
        self.assertEqual(sweep()["reminded"], [])                       # not yet 15 minutes
        later = now() + config.APPROVAL_REMINDER_S + 1
        self.assertEqual(sweep(at=later)["reminded"], [pid])
        self.assertEqual(sweep(at=later + 60)["reminded"], [])          # only once
        pm = get_store().get("permits", pid)
        self.assertEqual(pm["escalated_to"], ["issuer2"])
        self.assertEqual(pm["status"], "pending_approval")              # a reminder never approves
        outbox = get_store().list("chat_outbox")
        self.assertTrue(any("Backup issuer: issuer2" in m["message"]["text"] for m in outbox))

    def test_rule5_everything_logged(self):
        from saathi.audit_log import history
        self._to_draft()
        kinds = {r["kind"] for r in history(operator="op1")}
        for k in ("tool_call", "transition", "read_back_requested", "write_confirmed", "write_permit_draft"):
            self.assertIn(k, kinds)

    # ---------------------------------------------------------------- workflow behaviours
    def test_correction_changes_one_slot(self):
        from saathi import agent_tools as A
        from saathi import workflow
        sid, tag = self._start()
        wf = workflow.get(A._local_state["workflow_id"])
        A.trace_isolation()
        r = A.correct_request("work_type", "bearing change")
        wf2 = workflow.get(wf["id"])
        self.assertEqual(wf2["slots"]["work_type"], "bearing change")
        self.assertEqual(wf2["slots"]["tag"], tag)
        self.assertEqual(wf2["state"], "boundary_traced")
        self.assertTrue(A.correct_request("tag", tag.replace("-", " "))["unchanged"])
        doc = json.load(open(os.path.join(self.store_dir, "drawings.json")))[sid]
        other = next((n["tag"] for n in doc["nodes"] if n["kind"] == "pump" and n["tag"] != tag), None)
        if other:   # a different pump: re-located, boundary cleared, work type kept
            r = A.correct_request("tag", other.replace("-", " "))
            self.assertEqual(r["state"], "located")
            wf3 = workflow.get(wf["id"])
            self.assertNotIn("plan", wf3)
            self.assertEqual(wf3["slots"]["work_type"], "bearing change")

    def test_resume_after_reconnect(self):
        from saathi import agent_tools as A
        sid, tag = self._start()
        A.trace_isolation()
        wid = A._local_state["workflow_id"]
        A._local_state.clear()
        A._local_state.update(operator="op1", session_id="s2", sheet_id=sid)
        st = A.get_state()
        self.assertEqual(st["workflow_id"], wid)
        self.assertEqual(st["state"], "boundary_traced")
        r = A.start_isolation(tag.replace("-", " "))
        self.assertTrue(r.get("resumed"))

    def test_rules_block_active_permit_and_passing_valve(self):
        from saathi import agent_tools as A
        from saathi.store import get_store
        sid, tag, pid = self._to_draft()
        A._local_state.clear()
        A._local_state.update(operator="op9", session_id="s9", sheet_id=sid)
        A.start_isolation(tag.replace("-", " "))
        A.trace_isolation()
        r = A.check_isolation_rules(operator_says_stopped=True)
        self.assertEqual(r["state"], "blocked")
        self.assertEqual(r["stops"][0]["rule"], "active_permit")
        get_store().put("permits", pid, dict(get_store().get("permits", pid), status="withdrawn"))
        valve = get_store().get("workflows", A._local_state["workflow_id"])["plan"]["close"][0]["tag"]
        get_store().put("valve_status", valve, {"passing": True})
        r = A.check_isolation_rules(operator_says_stopped=True)
        self.assertEqual(r["stops"][0]["rule"], "valve_passing")

    def test_undo_window_and_issuer(self):
        from saathi import agent_tools as A, config
        from saathi.actions import decide_permit
        from saathi.store import get_store
        _, _, pid = self._to_draft()
        r = A.undo()
        self.assertTrue(r["undone"])
        self.assertEqual(get_store().get("permits", pid)["status"], "withdrawn")
        _, _, pid2 = self._to_draft()
        decide_permit(pid2, "approve", "issuer1", "issuer")
        self.assertEqual(A.undo()["reason"], "needs_permit_issuer")
        old = config.UNDO_WINDOW_S
        config.UNDO_WINDOW_S = -1
        try:
            st = A.get_state()
            s = st["steps"][0]
            A.record_valve_step(s["tag"])
            self._say("confirm")
            A.confirm_action()
            A.record_valve_step(s["tag"])
            self.assertEqual(A.undo()["reason"], "undo_window_passed")
        finally:
            config.UNDO_WINDOW_S = old

    def test_out_of_sequence_valve_refused(self):
        from saathi import agent_tools as A
        from saathi.actions import decide_permit
        _, _, pid = self._to_draft()
        decide_permit(pid, "approve", "issuer1", "issuer")
        steps = A.get_state()["steps"]
        if len(steps) < 2:
            self.skipTest("single-step plan")
        A.record_valve_step(steps[1]["tag"])
        self._say("confirm")
        A.confirm_action()
        self.assertEqual(A.record_valve_step(steps[1]["tag"])["error"], "out_of_sequence")

    def test_round_reading_range_and_correction(self):
        from saathi import agent_tools as A
        A._local_state.update(operator="op1", session_id="s1")
        A.log_round_reading("FT-102", 420.0, "m3/h")
        self._say("confirm")
        A.confirm_action()
        r = A.log_round_reading("FT-102", 420.0, "m3/h")
        self.assertTrue(r["out_of_range"])
        A.correct_round_reading(r["reading_id"], 42.0, "m3/h")
        self._say("confirm")
        A.confirm_action()
        c = A.correct_round_reading(r["reading_id"], 42.0, "m3/h")
        self.assertEqual(c["kept_previous"]["value"], 420.0)

    def test_every_answer_cites(self):
        from saathi import agent_tools as A
        sid, tag = self._sheet_with_pump()
        A._local_state.update(sheet_id=sid, session_id="s1")
        for r in (A.neighbors(tag), A.isolation_preview(tag), A.find_tag(tag)):
            self.assertEqual(r["citation"]["sheet_id"], sid)
            self.assertIn(tag, r["citation"]["tags"])

    def test_vision_merge_and_oracle_score(self):
        from saathi.tools.vision import merge_items
        found = [({"tag": "P-101", "kind": "pump", "box_2d": [490, 490, 510, 510]}, (0, 0, 1000, 1000)),
                 ({"tag": "P-101", "kind": "pump", "box_2d": [0, 0, 20, 20]}, (490, 490, 1000, 1000)),
                 ({"tag": "", "kind": "tee", "box_2d": [100, 100, 110, 110]}, (0, 0, 1000, 1000)),
                 ({"tag": "", "kind": "tee", "box_2d": [101, 101, 111, 111]}, (0, 0, 1000, 1000))]
        m = merge_items(found)
        self.assertEqual(len(m), 2)
        self.assertEqual(m[0]["votes"], 2)
        import copy
        from saathi.vision_eval import extract_score
        s = extract_score(self.data, os.path.join(self.store_dir, "vis"), parse_fn=lambda r, p: copy.deepcopy(r))
        for v in s["by_level"].values():
            self.assertEqual(v["tag_f1"], 1.0)
            if v["isolation_n"]:
                self.assertEqual(v["isolation_agreement"], 1.0)


if __name__ == "__main__":
    unittest.main()


class GeminiHarnessTest(unittest.TestCase):
    """The Gemini provider with a fake client: logprob confidence and the agreement fallback."""

    def _fake(self, replies, logprobs=True):
        from types import SimpleNamespace as NS

        class Models:
            def __init__(s):
                s.calls = []

            def generate_content(s, model, contents, config):
                s.calls.append(config)
                if getattr(config, "response_logprobs", None) and not logprobs:
                    raise RuntimeError("400 INVALID_ARGUMENT: logprobs is not supported for this model")
                txt = replies[min(len(s.calls) - 1, len(replies) - 1)]
                cands = [NS(token=t, log_probability=-0.05) for t in ['{"answer": ', '"P-101"', ', "confidence": 0.9}']]
                lp = NS(chosen_candidates=cands) if logprobs else None
                return NS(text=txt, usage_metadata=None, candidates=[NS(logprobs_result=lp)])
        return NS(models=Models())

    def test_logprob_confidence(self):
        from pidfactory.harness import Gemini, parse_reply
        g = Gemini("gemini-test", client=self._fake(['{"answer": "P-101", "confidence": 0.9}']))
        txt, meta = g.ask({"question": "q", "answer_type": "tag"}, None, text_only=True)
        self.assertEqual(parse_reply(txt)["answer"], "P-101")
        self.assertAlmostEqual(meta["answer_prob"], 0.9512, places=3)

    def test_agreement_fallback(self):
        from pidfactory.harness import Gemini
        replies = ['{"answer": "P-101"}', '{"answer": "P-101"}', '{"answer": "P-101"}', '{"answer": "P-110"}',
                   '{"answer": "P-101"}', '{"answer": "P-110"}', '{"answer": "P-101"}']
        g = Gemini("gemini-test", client=self._fake(replies, logprobs=False))
        g.samples = 5
        txt, meta = g.ask({"question": "q", "answer_type": "tag"}, None, text_only=True)
        self.assertFalse(g.use_logprobs)
        self.assertEqual(meta["confidence_method"], "agreement_5")
        self.assertAlmostEqual(meta["answer_prob"], 0.6)

    def test_provider_specs(self):
        from pidfactory.harness import make_provider
        g = make_provider("gemini:gemini-3.8-flash@tiles", [], "high")
        self.assertTrue(g.tiles)
        self.assertEqual(make_provider("gemini:x@low", []).media_resolution, "low")
        with self.assertRaises(ValueError):
            make_provider("unknown:model", [])
