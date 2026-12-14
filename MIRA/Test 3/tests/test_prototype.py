"""Verification for Stage 0-3 prototype. Run: python -m unittest discover -s tests -v"""

import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from local_ai.core import AssistantCore  # noqa: E402
from local_ai.enforcer import (EnforcerClient, check_policy,  # noqa: E402
                               default_policy, save_policy)
from local_ai.environments import SimulatedApp  # noqa: E402
from local_ai.experiments import evaluate, train  # noqa: E402
from local_ai.learner import Learner  # noqa: E402
from local_ai.memory import Memory  # noqa: E402
from local_ai.resource_monitor import rss_mb  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class LearningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.learner = Learner(mode="abstract")
        train(SimulatedApp("A"), cls.learner, 150, seed=7)
        cls.exact = Learner(mode="exact")
        train(SimulatedApp("A"), cls.exact, 150, seed=7)

    def test_learns_in_training_app(self):
        r = evaluate(lambda: SimulatedApp("A"), self.learner, 30, 99)
        self.assertGreaterEqual(r["success_rate"], 0.85)

    def test_transfers_to_unseen_renamed_app(self):
        r = evaluate(lambda: SimulatedApp("B"), self.learner, 30, 99)
        self.assertGreaterEqual(r["success_rate"], 0.8)

    def test_exact_memoriser_cannot_transfer(self):
        learned = evaluate(lambda: SimulatedApp("B"), self.learner, 30, 99)
        exact = evaluate(lambda: SimulatedApp("B"), self.exact, 30, 99)
        self.assertGreater(learned["success_rate"] - exact["success_rate"], 0.3)

    def test_persistence_across_restart(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "m.json")
            self.learner.save(path)
            loaded = Learner.load(path)
        self.assertEqual(loaded.transitions_seen, self.learner.transitions_seen)
        r = evaluate(lambda: SimulatedApp("B"), loaded, 30, 99)
        self.assertGreaterEqual(r["success_rate"], 0.8)


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.mem = Memory(os.path.join(self.td.name, "mem.db"))

    def tearDown(self):
        self.mem.close()
        self.td.cleanup()

    def test_fact_recall_and_audit_chain(self):
        self.mem.remember("project", "the demo uses unittest")
        self.mem.audit("ai", "test", "x")
        hits = self.mem.recall("unittest demo")
        self.assertTrue(hits)
        ok, _ = self.mem.verify_audit()
        self.assertTrue(ok)
        self.mem.db.execute("UPDATE audit SET detail='tampered'")
        self.mem.db.commit()
        ok, _ = self.mem.verify_audit()
        self.assertFalse(ok)  # tampering breaks the hash chain


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = self.td.name
        self.policy = default_policy(self.root)

    def tearDown(self):
        self.td.cleanup()

    def test_defaults(self):
        inside = os.path.join(self.root, "f.txt")
        allow, _ = check_policy(self.policy, {"category": "file_read", "path": inside})
        self.assertTrue(allow)
        allow, reason = check_policy(self.policy, {"category": "file_read", "path": r"C:\Windows\win.ini"})
        self.assertFalse(allow)
        allow, _ = check_policy(self.policy, {"category": "file_delete", "path": inside})
        self.assertFalse(allow)
        allow, reason = check_policy(self.policy, {"category": "policy_change"})
        self.assertFalse(allow)
        self.assertIn("control_panel", reason)

    def test_paused_denies_everything(self):
        self.policy["paused"] = True
        allow, reason = check_policy(
            self.policy, {"category": "file_read", "path": self.root})
        self.assertFalse(allow)
        self.assertEqual(reason, "paused_by_user")

    def test_enforcer_server_and_fail_closed_client(self):
        port = free_port()
        policy_path = os.path.join(self.root, "policy.json")
        save_policy(policy_path, self.policy)
        proc = subprocess.Popen(
            [sys.executable, "-m", "local_ai.enforcer_server",
             "--policy", policy_path, "--port", str(port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            client = EnforcerClient(port=port, timeout=1.0)
            deadline = time.time() + 10
            allowed = False
            while time.time() < deadline:
                allowed, _ = client.check("file_read", path=os.path.join(self.root, "f.txt"))
                if allowed:
                    break
                time.sleep(0.2)
            self.assertTrue(allowed)
            denied, _ = client.check("network")
            self.assertFalse(denied)
            denied, _ = client.check("policy_change")
            self.assertFalse(denied)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
        # enforcer down -> fail closed
        dead = EnforcerClient(port=port, timeout=0.5)
        allow, reason = dead.check("file_read", path=self.root)
        self.assertFalse(allow)
        self.assertEqual(reason, "enforcer_unavailable_fail_closed")


class CoreTests(unittest.TestCase):
    def test_spec_goal_example(self):
        with tempfile.TemporaryDirectory() as td:
            core = AssistantCore(data_dir=td)
            try:
                self.assertEqual(core.handle_message(
                    "goal I don't want to open games during study time"), "Saved.")
                reply = core.handle_message("I'm opening a game")
                self.assertIn("exception?", reply)
                self.assertEqual(core.handle_message("remember water the plants"),
                                 "Noted.")
                self.assertIn("plants", core.handle_message("plants"))
            finally:
                core.close()

    def test_rss_under_idle_target(self):
        mb = rss_mb()
        self.assertIsNotNone(mb)
        self.assertLess(mb, 100)


if __name__ == "__main__":
    unittest.main()
