"""Persistent lightweight core (spec 14A) + user/context model (14G).

Event-driven and idle-quiet: no polling loops. The REPL blocks on input;
the floating UI blocks on Tk's event loop. Expensive work (training,
code loops) happens only on request and is released afterwards (spec 3.3).

Boundary rule enforced here: conversational handling (`handle_message`)
can remember facts/goals and *request* gated operations through the
enforcer. It can never change policy - pausing/policy live in the Control
Panel (spec 12.2). Operator console commands in main.py that toggle pause
are user-at-the-console actions, equivalent to running the panel CLI.
"""

from __future__ import annotations

import os
import re

from .enforcer import EnforcerClient, load_policy
from .learner import Learner
from .memory import Memory
from .resource_monitor import rss_mb

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
MEMORY_PATH = os.path.join(DATA_DIR, "memory.db")
MODEL_PATH = os.path.join(DATA_DIR, "model.json")
POLICY_PATH = os.path.join(DATA_DIR, "policy.json")

_STOP = {"the", "and", "this", "that", "with", "during", "time",
         "want", "dont", "don't", "should", "would", "have", "opening"}


def _stem(word):
    w = re.sub(r"[^a-z0-9]", "", word.lower())
    for suf in ("ing", "edly", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _content_words(text):
    return {_stem(w) for w in text.split()
            if len(_stem(w)) > 3 and _stem(w) not in _STOP}


class AssistantCore:
    def __init__(self, data_dir=DATA_DIR):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.memory_path = os.path.join(data_dir, "memory.db")
        self.model_path = os.path.join(data_dir, "model.json")
        self.policy_path = os.path.join(data_dir, "policy.json")
        self.memory = Memory(self.memory_path)
        if os.path.exists(self.model_path):
            self.learner = Learner.load(self.model_path)
        else:
            self.learner = Learner(mode="abstract")
        self.enforcer = EnforcerClient()

    # -- persistence through the gate ------------------------------------
    def save_model(self):
        allow, reason = self.enforcer.check(
            "file_create", path=self.model_path, detail="save learned model")
        if not allow:
            self.memory.audit("ai", "model_save_denied", reason)
            return False, reason
        self.learner.save(self.model_path)
        self.memory.audit("ai", "model_saved",
                          f"transitions={self.learner.transitions_seen}")
        return True, "saved"

    # -- training (Stage 3) ----------------------------------------------
    def train(self, episodes=150, seed=7):
        from .environments import SimulatedApp
        from .experiments import evaluate, train as train_fn
        results = train_fn(SimulatedApp("A"), self.learner, episodes, seed)
        ok = sum(1 for r in results if r[0])
        self.memory.log_episode("SimulatedAppA", "training-batch",
                                ok >= episodes // 2, episodes,
                                sum(r[2] for r in results))
        self.memory.audit("ai", "training", f"{episodes} episodes, {ok} succeeded")
        saved, reason = self.save_model()
        transfer = evaluate(lambda: SimulatedApp("B"), self.learner, 30, 99)
        return {"episodes": episodes, "training_successes": ok,
                "model_saved": saved, "save_reason": reason,
                "transfer_eval_B": transfer}

    # -- user goals / concise replies (spec 7, 10) ------------------------
    def check_conflict(self, message):
        msg_words = _content_words(message)
        for goal in self.memory.active_goals():
            negative = any(w in goal.lower() for w in
                           ("don't", "do not", "avoid", "never", "not "))
            if negative and _content_words(goal) & msg_words:
                return goal
        return None

    def handle_message(self, text):
        """One short reply. Understand more, say less (spec 7.1)."""
        t = text.strip()
        low = t.lower()
        if low.startswith("remember "):
            self.memory.remember("note", t[9:].strip(), kind="explicit")
            self.memory.audit("user", "remember", t[9:].strip()[:80])
            return "Noted."
        if low.startswith("goal "):
            self.memory.add_goal(t[5:].strip())
            self.memory.audit("user", "goal_added", t[5:].strip()[:80])
            return "Saved."
        conflict = self.check_conflict(t)
        if conflict:
            return f"You planned: {conflict}. Is this an exception?"
        facts = self.memory.recall(t, limit=1)
        if facts:
            return facts[0]["value"][:120]
        return "Nothing noted."

    # -- status ------------------------------------------------------------
    def policy_paused(self):
        try:
            return bool(load_policy(self.policy_path).get("paused"))
        except Exception:
            return None  # no policy yet -> enforcer will fail closed anyway

    def status(self):
        return {
            "learner": self.learner.stats(),
            "memory": self.memory.stats(),
            "goals": self.memory.active_goals(),
            "rss_mb": rss_mb(),
            "paused": self.policy_paused(),
            "idle_target_mb": 100,
        }

    def close(self):
        self.memory.close()
