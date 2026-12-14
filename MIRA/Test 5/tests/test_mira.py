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
        self.assertIn("isn't running", reply)
        self.assertIn("Start enforcer", reply)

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


class TestQtPanel(unittest.TestCase):
    def test_qt_available_when_pyqt6_installed(self):
        from mira.control_panel import qt_available
        try:
            import PyQt6.QtWidgets  # noqa: F401
        except Exception:
            self.skipTest("PyQt6 not installed")
        self.assertTrue(qt_available())


class TestNotepadInfo(unittest.TestCase):
    def test_info_shape_and_modern_detection(self):
        from mira.notepad_driver import notepad_info
        info = notepad_info()
        self.assertIn(info["preferred"], ("modern", "classic"))
        self.assertIn("txt_default_is_modern", info)
        self.assertIn("classic_exe", info)
        if info["modern_app_id"]:
            self.assertIn("Notepad", info["modern_app_id"])


class TestNLU(unittest.TestCase):
    PARAPHRASES = [
        ("So what can u do", "capabilities"),
        ("what can you do for me please", "capabilities"),
        ("show me your abilities", "capabilities"),
        ("open spotify please", "open_app"),
        ("launch the calculator", "open_app"),
        ("start paint for me", "open_app"),
        ("close spotify", "close_app"),
        ("what am i doing right now", "space_query"),
        ("look at my screen and tell me", "space_query"),
        ("what apps can you open", "app_list"),
        ("play some music", "play_music"),
        ("i am bored", "feeling_chat"),
        ("talk to me", "friend_chat"),
        ("train yourself for 80 episodes", "train"),
        ("how much ram are you using", "status"),
        ("what have you learned so far", "learned"),
        ("find my notes folder", "find_file"),
        ("tell me a joke please", "joke"),
        ("what time is it right now", "time"),
        ("who are you", "identity"),
    ]

    def test_paraphrases(self):
        from mira.nlu import Understanding
        nlu = Understanding()
        misses = []
        for phrase, want in self.PARAPHRASES:
            got, conf, _ = nlu.classify(phrase)
            if got != want:
                misses.append((phrase, want, got, round(conf, 2)))
        self.assertEqual(misses, [], f"misclassified: {misses}")

    def test_teach_learns_new_phrasing(self):
        from mira.nlu import Understanding
        nlu = Understanding()
        got, _c, _s = nlu.classify("spoti time oclock")
        self.assertNotEqual(got, "time")
        self.assertTrue(nlu.teach("spoti time oclock", "time"))
        got, _c, _s = nlu.classify("spoti time oclock")
        self.assertEqual(got, "time")

    def test_slots(self):
        from mira.nlu import extract_app_name, extract_write_text
        self.assertEqual(extract_app_name("open up the Spotify app please"),
                         "Spotify")
        # vocative name after the app is not part of the app name
        self.assertEqual(extract_app_name("open spotify mira"), "spotify")
        self.assertEqual(extract_app_name("close Calculator"), "Calculator")
        self.assertEqual(extract_write_text("write Hello World in notepad"),
                         "Hello World")


class TestApps(unittest.TestCase):
    def _catalog(self):
        from mira.apps import AppEntry
        return [AppEntry("Spotify", "exe", r"C:\fake\spotify.exe"),
                AppEntry("Calculator", "store", "MS.Calc!App"),
                AppEntry("Paint", "store", "MS.Paint!App"),
                AppEntry("Visual Studio Code", "shortcut", r"C:\x\Code.lnk"),
                AppEntry("Notepad", "exe", r"C:\Windows\notepad.exe")]

    def test_fuzzy_match(self):
        from mira.apps import match_app
        cat = self._catalog()
        self.assertEqual(match_app("spotify", cat)[0].name, "Spotify")
        self.assertEqual(match_app("spoti", cat)[0].name, "Spotify")
        self.assertEqual(match_app("calculator app", cat)[0].name, "Calculator")
        self.assertEqual(match_app("vs code", cat)[0].name, "Visual Studio Code")
        entry, _c, _cand = match_app("zyxwv nonexistent", cat)
        self.assertIsNone(entry)


class _AllowAll:
    def check(self, category, path="", detail=""):
        return True, "allowed"


class TestSpaceAndGenericApps(unittest.TestCase):
    def setUp(self):
        self.mira = Mira(data_dir=tempfile.mkdtemp())
        self.mira.enforcer = _AllowAll()

    def tearDown(self):
        self.mira.close()

    def _fake_snap(self):
        return {
            "ts": 0, "hour": 19, "foreground": {
                "app": "pycharm64.exe", "title": "my_project - main.py", "pid": 1},
            "windows": [{"app": "pycharm64.exe", "title": "my_project", "pid": 1},
                        {"app": "chrome.exe", "title": "Docs - Chrome", "pid": 2}],
            "idle_seconds": 5,
            "roots": [{"root": "/work", "exists": True, "file_count": 42,
                       "kinds": {"code": 30, "document": 12},
                       "recent": ["/work/my_project/main.py"]}],
        }

    def test_space_query_answers_from_snapshot(self):
        self.mira.observer = lambda roots, windows: self._fake_snap()
        reply = self.mira.handle_message("what am i doing")
        self.assertIn("PyCharm", reply)
        self.assertIn("main.py", reply)

    def test_profile_inference_conservative(self):
        from mira.profile import infer_patterns
        self.assertEqual(infer_patterns([]), [])
        one = [self._fake_snap()]
        self.assertEqual(infer_patterns(one), [])  # single sighting != pattern
        many = []
        for i in range(8):
            s = self._fake_snap()
            s["hour"] = 19
            many.append(s)
        pats = infer_patterns(many)
        keys = {p["key"] for p in pats}
        self.assertIn("top_app", keys)
        self.assertTrue(all(p["kind"] if "kind" in p else "inferred"
                            for p in pats))

    def test_generic_open_and_close_with_fake_launcher(self):
        from mira.apps import AppEntry
        self.mira._catalog = [AppEntry("Spotify", "exe", r"C:\fake\spotify.exe")]
        launched = {}
        self.mira._launch_fn = lambda e: launched.update(
            {"name": e.name}) or {"pid": 777, "entry": e.name}
        reply = self.mira.handle_message("open spotify")
        self.assertIn("Opened Spotify", reply)
        self.assertEqual(launched.get("name"), "Spotify")
        self.assertIn("spotify", self.mira._open_apps)

    def test_enforcer_down_wording(self):
        # panel settings saved but service down -> say exactly that
        reply = self.mira._notepad_denied_reply("enforcer_unavailable_fail_closed")
        self.assertIn("isn't running", reply)
        self.assertIn("Start enforcer", reply)

    def test_open_not_found_is_honest(self):
        from mira.apps import AppEntry
        self.mira._catalog = [AppEntry("Spotify", "exe", r"C:\fake\spotify.exe")]
        reply = self.mira.handle_message("open zyqxwplm")
        self.assertIn("couldn't find", reply.lower())

    def test_teach_via_chat_persists(self):
        reply = self.mira.handle_message("teach blorp stuff means time")
        self.assertIn("remember", reply.lower())
        reply2 = self.mira.handle_message("blorp stuff")
        self.assertIn(":", reply2)  # a time reply


if __name__ == "__main__":
    unittest.main()
