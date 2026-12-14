"""Tests for Mira Test 4. Run: python -m unittest discover -s tests -v

Fast tests use small episode counts; the full numbers are in
``python -m mira.experiments``.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from mira.agent import Agent
from mira.code_loop import closed_loop_fix, failure_signature, run_unittests
from mira.core import Mira, evaluate, train_on
from mira.enforcer import check_policy, default_policy
from mira.enforcer_server import start_in_thread
from mira.environments import FileSandbox, SimulatedApp2
from mira.learner import Learner
from mira.memory import Memory


class TestMemoryAndAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.mem = Memory(os.path.join(self.tmp, "m.db"))

    def tearDown(self):
        self.mem.close()

    def test_explicit_not_overridden_and_audit_chain(self):
        self.mem.remember("note", "likes chess", kind="explicit")
        self.mem.remember("note", "likes chess", kind="inferred", confidence=0.4)
        self.mem.audit("ai", "test_event", "x")
        ok, _ = self.mem.verify_audit()
        self.assertTrue(ok)
        facts = self.mem.all_facts()
        self.assertEqual(len(facts), 1)  # reinforced, not duplicated
        self.assertEqual(facts[0]["kind"], "explicit")

    def test_tamper_detected(self):
        self.mem.audit("ai", "e1", "d1")
        self.mem.db.execute("UPDATE audit SET detail='forged' WHERE seq=1")
        self.mem.db.commit()
        ok, _ = self.mem.verify_audit()
        self.assertFalse(ok)

    def test_forget(self):
        self.mem.remember("note", "secret password hint", kind="explicit")
        self.assertEqual(self.mem.forget("password"), 1)
        self.assertEqual(self.mem.all_facts(), [])


class TestPolicy(unittest.TestCase):
    def test_fail_closed_and_no_self_grant(self):
        p = default_policy([self._tmp()])
        ok, why = check_policy(p, {"category": "policy_change"})
        self.assertFalse(ok)
        ok, _ = check_policy(p, {"category": "network"})
        self.assertFalse(ok)
        ok, _ = check_policy(p, {"category": "computer_operate"})
        self.assertFalse(ok)  # off by default

    def test_outside_root_denied(self):
        p = default_policy([self._tmp()])
        p["allow"]["file_read"] = True
        ok, why = check_policy(p, {"category": "file_read",
                                   "path": r"C:\Windows\system.ini"})
        self.assertFalse(ok)
        self.assertIn("outside_allowed_roots", why)

    def _tmp(self):
        return tempfile.mkdtemp()


class TestSimLearning(unittest.TestCase):
    def test_learns_and_transfers_small(self):
        learner = Learner()
        train_on(SimulatedApp2("A", seed=7), learner, 60, seed=7,
                 goals=("submit_form",))
        res = evaluate(lambda: SimulatedApp2("B", seed=11), learner, 12, 5,
                       ("submit_form",))
        self.assertGreaterEqual(res["success_rate"], 0.75)

    def test_irrelevant_clues_not_selected(self):
        learner = Learner()
        train_on(SimulatedApp2("A", seed=7), learner, 60, seed=7,
                 goals=("submit_form", "save_draft"))
        sel = learner.select_features()
        self.assertNotIn("colour", sel)
        self.assertNotIn("app", sel)
        self.assertNotIn("label", sel)
        # widget type is already carried by the action signature
        # (click|button|P), so conditioning on the action makes it
        # redundant; the learned *context* clues are the state features.
        self.assertIn("has_text", sel)

    def test_eval_does_not_learn(self):
        learner = Learner()
        before = learner.transitions_seen
        evaluate(lambda: SimulatedApp2("A", seed=3), learner, 5, 9,
                 ("submit_form",))
        self.assertEqual(learner.transitions_seen, before)

    def test_delayed_save_learned(self):
        learner = Learner()
        train_on(SimulatedApp2("A", seed=7), learner, 60, seed=7,
                 goals=("save_draft",))
        self.assertIsNotNone(learner.delayed_lag)
        self.assertGreaterEqual(learner.delayed_lag, 1)
        res = evaluate(lambda: SimulatedApp2("A", seed=12), learner, 10, 3,
                       ("save_draft",))
        self.assertGreaterEqual(res["success_rate"], 0.7)

    def test_save_load_retains(self):
        learner = Learner()
        train_on(SimulatedApp2("A", seed=7), learner, 40, seed=7,
                 goals=("submit_form",))
        path = os.path.join(tempfile.mkdtemp(), "model.json")
        learner.save(path)
        loaded = Learner.load(path)
        self.assertEqual(loaded.transitions_seen, learner.transitions_seen)
        res = evaluate(lambda: SimulatedApp2("B", seed=13), loaded, 10, 8,
                       ("submit_form",))
        self.assertGreaterEqual(res["success_rate"], 0.7)


def _make_project(root, add_impl):
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "calc.py"), "w") as f:
        f.write(f"def add(a, b):\n    {add_impl}\n\n\n"
                "def sub(a, b):\n    return a - b\n")
    with open(os.path.join(root, "test_calc.py"), "w") as f:
        f.write("import unittest\nfrom calc import add, sub\n\n\n"
                "class T(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertEqual(add(2, 3), 5)\n")


class TestCodeLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        from mira.enforcer import ensure_policy, save_policy
        policy = ensure_policy(os.path.join(self.data, "policy.json"),
                               [self.tmp])
        policy["allow"]["process_execute"] = True
        policy["require_approval"] = []
        save_policy(os.path.join(self.data, "policy.json"), policy)
        self.server, _ = start_in_thread(self.data)
        self.mira = Mira(data_dir=self.data)

    def tearDown(self):
        self.mira.close()
        self.server.shutdown()

    def test_learned_repair_applies_to_unseen_project(self):
        p1 = os.path.join(self.tmp, "p1")
        _make_project(p1, "return a - b")
        sig = failure_signature(run_unittests(p1)["tail"], p1)[0]
        self.mira.teach_repair(sig, "def add(a, b):\n    return a - b",
                               "def add(a, b):\n    return a + b")
        p2 = os.path.join(self.tmp, "p2")
        _make_project(p2, "return a - b")
        res = closed_loop_fix(p2, self.mira.enforcer, self.mira.memory,
                              apply=True)
        self.assertEqual(res["status"], "fixed_applied_and_verified")
        self.assertTrue(run_unittests(p2)["passed"])

    def test_unknown_bug_refused_and_untouched(self):
        p = os.path.join(self.tmp, "p3")
        _make_project(p, "return a * b")
        target = os.path.join(p, "calc.py")
        before = open(target, "rb").read()
        res = closed_loop_fix(p, self.mira.enforcer, self.mira.memory,
                              apply=True)
        self.assertEqual(res["status"], "no_learned_repair_for_signature")
        self.assertEqual(open(target, "rb").read(), before)

    def test_denied_without_enforcer(self):
        p = os.path.join(self.tmp, "p4")
        _make_project(p, "return a - b")
        self.server.shutdown()
        res = closed_loop_fix(p, self.mira.enforcer, self.mira.memory)
        self.assertEqual(res["status"], "refused_no_permission")


class TestFileSandbox(unittest.TestCase):
    def test_real_files_verified(self):
        tmp = tempfile.mkdtemp()
        learner = Learner()
        env_a = FileSandbox(os.path.join(tmp, "a"), "A")
        train_on(env_a, learner, 25, seed=9, goals=("organise",))
        env_b = FileSandbox(os.path.join(tmp, "b"), "B")
        agent = Agent(env_b, learner, seed=10)
        agent.run_episode("organise", learn=False)
        v = env_b.verify_independently()
        self.assertTrue(v["success"], v)


class TestConversation(unittest.TestCase):
    def setUp(self):
        self.mira = Mira(data_dir=tempfile.mkdtemp())

    def tearDown(self):
        self.mira.close()

    def test_goal_conflict_concise(self):
        self.mira.handle_message("goal don't open games during study time")
        reply = self.mira.handle_message("i'm opening a game")
        self.assertIn("exception", reply.lower())
        self.assertLess(len(reply), 120)

    def test_greeting_help_and_fallback_talk(self):
        self.assertIn("Mira", self.mira.handle_message("Hello"))
        self.assertIn("train", self.mira.handle_message("help").lower())
        self.assertIn("Mira", self.mira.handle_message("what is your name"))
        reply = self.mira.handle_message("xyzzy frobnicate")
        self.assertNotEqual(reply, "Nothing noted.")
        self.assertIn("help", reply.lower())

    def test_name_memory(self):
        self.mira.handle_message("my name is Priya")
        reply = self.mira.handle_message("what is my name")
        self.assertIn("Priya", reply)
        self.assertIn("Priya", self.mira.handle_message("hello"))

    def test_calculator_and_time(self):
        self.assertIn("108", self.mira.handle_message("what is 12 * 9"))
        self.assertIn("8", self.mira.handle_message("2+2*3"))
        self.assertIn(":", self.mira.handle_message("what time is it"))

    def test_open_notepad_denied_without_enforcer(self):
        # no enforcer running -> fail-closed denial WITH guidance, never a crash
        reply = self.mira.handle_message("open notepad")
        self.assertIn("can't operate Notepad", reply)
        self.assertIn("Control Panel", reply)

    def test_what_have_you_learned_fresh(self):
        reply = self.mira.handle_message("what have you learned")
        self.assertIn("Nothing learned yet", reply)


class TestVoice(unittest.TestCase):
    def test_shorten_for_speech(self):
        from mira.voice import shorten_for_speech
        short = shorten_for_speech("One. Two. " + "word " * 200)
        self.assertLessEqual(len(short), 220)
        self.assertTrue(short.startswith("One."))

    def test_speak_disabled_is_silent_noop(self):
        os.environ["MIRA_DISABLE_VOICE"] = "1"
        try:
            from mira.voice import speak
            self.assertFalse(speak("hello"))
        finally:
            del os.environ["MIRA_DISABLE_VOICE"]


if __name__ == "__main__":
    unittest.main()
