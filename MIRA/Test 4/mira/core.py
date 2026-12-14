"""Mira's persistent core (spec 14A) + user model (14G) + gated operations.

Event-driven: no polling loops, no threads of its own. Work happens when a
message/command arrives; expensive components (training, code loop,
Notepad driver) load on demand and are released after (spec 3.3).

Every consequential operation asks the enforcer first (spec 12.3): saving
the model (file_create), fixing code (process_execute + file_modify),
operating a real application (computer_operate). Conversation can never
change policy (spec 12.2) - ``handle_message`` has no code path that writes
policy.json.

New in Test 4 vs Test 3's core: behavioural probing of an unfamiliar app
(spec 5.1 steps 2-5 made literal), a real-filesystem task driver, the real
Notepad driver behind ``computer_operate``, and repair-pattern teaching.
"""

from __future__ import annotations

import ast
import operator
import os
import re
from datetime import datetime

from .agent import Agent, _outcome_sig
from .enforcer import EnforcerClient, load_policy
from .environments import SimulatedApp2
from .learner import Learner
from .memory import Memory
from .resource_monitor import rss_mb

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, "data")

_STOP = {"the", "and", "this", "that", "with", "during", "time", "want",
         "dont", "don't", "should", "would", "have", "opening"}


def _stem(word):
    w = re.sub(r"[^a-z0-9]", "", word.lower())
    for suf in ("ing", "edly", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _content_words(text):
    return {_stem(w) for w in text.split()
            if len(_stem(w)) > 3 and _stem(w) not in _STOP}


def evaluate(env_factory, learner, n=30, seed=99, goals=("submit_form",)):
    """Frozen-model evaluation: records NO transitions (no eval leakage)."""
    agent_cache = {}
    results = []
    for i in range(n):
        env = env_factory()
        goal = goals[i % len(goals)]
        if id(env) not in agent_cache:
            agent_cache[id(env)] = Agent(env, learner, seed=seed + i)
        agent = agent_cache[id(env)]
        agent.env = env
        results.append(agent.run_episode(goal, learn=False))
    ok = sum(1 for r in results if r["success"])
    return {"n": n, "success_rate": ok / n if n else 0.0,
            "successes": ok,
            "avg_steps": sum(r["steps"] for r in results) / max(1, n),
            "avg_errors": sum(r["errors"] for r in results) / max(1, n)}


def train_on(env, learner, episodes=120, seed=1,
             goals=("submit_form", "save_draft", "submit_and_save")):
    agent = Agent(env, learner, seed=seed, epsilon=0.30)
    results = []
    for i in range(episodes):
        results.append(agent.run_episode(goals[i % len(goals)], learn=True))
    return results


class Mira:
    def __init__(self, data_dir=DATA_DIR, learner_mode="learned"):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.memory_path = os.path.join(data_dir, "memory.db")
        self.model_path = os.path.join(data_dir, "model.json")
        self.policy_path = os.path.join(data_dir, "policy.json")
        self.portfile = os.path.join(data_dir, "enforcer.port")
        self.memory = Memory(self.memory_path)
        if os.path.exists(self.model_path):
            self.learner = Learner.load(self.model_path)
        else:
            self.learner = Learner(mode=learner_mode)
        self.enforcer = EnforcerClient(portfile=self.portfile)
        self._notepad = None  # {"pid": int, "path": str} when Mira opened it

    # -- gated persistence ---------------------------------------------------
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

    # -- training / probing ----------------------------------------------------
    def train_sim(self, variant="A", episodes=120, seed=7):
        env = SimulatedApp2(variant, seed=seed)
        results = train_on(env, self.learner, episodes, seed=seed)
        ok = sum(1 for r in results if r["success"])
        self.memory.log_episode(f"SimApp2{variant}", "training-batch",
                                ok >= episodes // 2, episodes,
                                sum(r["errors"] for r in results))
        self.memory.audit("ai", "training",
                          f"variant={variant} episodes={episodes} ok={ok}")
        saved, reason = self.save_model()
        transfer = evaluate(lambda: SimulatedApp2("B", seed=seed + 1000),
                            self.learner, 30, seed=4242)
        return {"episodes": episodes, "training_successes": ok,
                "model_saved": saved, "save_reason": reason,
                "transfer_eval_B": transfer,
                "selected_features": self.learner.select_features()}

    def probe_app(self, variant="B", probes=12):
        """Behavioural probing (spec 5.1): in a sacrificial episode, try each
        available action once from the initial state, record what changed,
        and report effect signatures per abstract action. This is how Mira
        characterises an unfamiliar app *before* trusting transfer."""
        env = SimulatedApp2(variant, seed=3)
        report = {}
        for action in env.actions():
            obs = env.reset("submit_form")
            feats = env.feature_dict(obs, action)
            sig = env.action_sig(obs, action)
            _o, delta, reward, _done, info = env.step(action)
            report.setdefault(f"{action.verb}|{action.wid}", {
                "abstract": sig,
                "label": (obs.widget(action.wid).label if action.wid else ""),
                "delta": delta, "error": info.get("error")})
            self.learner.record(feats, sig,
                                _outcome_sig(info.get("error"), delta),
                                delta, reward)
        return report

    # -- real filesystem tasks -------------------------------------------------
    def file_task_demo(self, sandbox_root, variant="B", train_episodes=25):
        from .environments import FileSandbox
        env = FileSandbox(os.path.join(sandbox_root, variant), variant)
        agent = Agent(env, self.learner, seed=5, epsilon=0.2)
        for _ in range(train_episodes):
            agent.run_episode("organise", learn=True)
        # fresh unseen names, frozen model
        env2 = FileSandbox(os.path.join(sandbox_root, variant + "-eval"), variant)
        agent2 = Agent(env2, self.learner, seed=6)
        res = agent2.run_episode("organise", learn=False)
        verified = env2.verify_independently()
        self.memory.log_episode("FileSandbox", variant, verified["success"],
                                res["steps"], res["errors"])
        self.memory.audit("ai", "file_task",
                          f"sandbox={env2.root} verified={verified['success']}")
        return {"episode": res, "verified": verified}

    # -- real application (Notepad) ---------------------------------------------
    def _default_note_path(self):
        return os.path.join(self.data_dir, "sandbox", "note.txt")

    def _notepad_denied_reply(self, reason):
        return ("I can't operate Notepad yet: %s. To allow it: start the "
                "enforcer (run_enforcer.bat), then in the Control Panel "
                "allow + approve computer_operate." % reason)

    def notepad_open(self, path=None):
        path = path or self._default_note_path()
        allow, reason = self.enforcer.check(
            "computer_operate", path=path, detail="open Notepad")
        if not allow:
            self.memory.audit("ai", "notepad_open_denied", reason)
            return {"status": "denied", "reason": reason}
        if self._notepad:
            return {"status": "already_open", "path": self._notepad["path"],
                    "pid": self._notepad["pid"]}
        from .notepad_driver import open_notepad
        result = open_notepad(path)
        self._notepad = {"pid": result["pid"], "path": result["path"]}
        self.memory.audit("ai", "notepad_opened", f"{path} pid={result['pid']}")
        result["status"] = "opened"
        return result

    def notepad_close(self):
        if not self._notepad:
            return {"status": "not_open"}
        allow, reason = self.enforcer.check(
            "computer_operate", path=self._notepad["path"],
            detail="close Notepad")
        if not allow:
            self.memory.audit("ai", "notepad_close_denied", reason)
            return {"status": "denied", "reason": reason}
        from .notepad_driver import close_notepad
        closed = close_notepad(self._notepad["pid"])
        self.memory.audit("ai", "notepad_closed",
                          f"pid={self._notepad['pid']} closed={closed}")
        if closed:
            self._notepad = None
        return {"status": "closed" if closed else "close_failed"}

    def notepad_write(self, path, text):
        allow, reason = self.enforcer.check(
            "computer_operate", path=path, detail="operate Notepad")
        if not allow:
            self.memory.audit("ai", "notepad_denied", reason)
            return {"status": "denied", "reason": reason}
        from .notepad_driver import write_in_notepad, write_into_open_notepad
        if self._notepad and \
                os.path.abspath(path) == os.path.abspath(self._notepad["path"]):
            try:
                result = write_into_open_notepad(
                    self._notepad["pid"], path, text)
            except Exception:
                self._notepad = None
                result = write_in_notepad(path, text)
        else:
            result = write_in_notepad(path, text)
        self.memory.audit("ai", "notepad_write",
                          f"{path} verified={result['verified']}")
        self.memory.remember(f"notepad:{os.path.abspath(path)[:60]}",
                             "written+verified" if result["verified"]
                             else "written_UNVERIFIED",
                             kind="observed", confidence=1.0,
                             provenance="read-back from disk")
        result["status"] = "verified" if result["verified"] else "unverified_mismatch"
        return result

    # -- coding ------------------------------------------------------------------
    def code_fix(self, project_dir, apply=False):
        from .code_loop import closed_loop_fix
        result = closed_loop_fix(project_dir, self.enforcer, self.memory,
                                 apply=apply)
        return result

    def teach_repair(self, signature, find_text, replace_text):
        # console users type a literal \n for a newline in multi-line patches
        find_text = find_text.replace("\\n", "\n")
        replace_text = replace_text.replace("\\n", "\n")
        self.memory.teach_repair(signature, find_text, replace_text)
        self.memory.audit("user", "repair_taught",
                          f"{signature}: {find_text!r} -> {replace_text!r}")
        return "Pattern recorded."

    # -- user goals / concise replies (spec 7, 10) --------------------------------
    def check_conflict(self, message):
        msg_words = _content_words(message)
        for goal in self.memory.active_goals():
            negative = any(w in goal.lower() for w in
                           ("don't", "do not", "avoid", "never", "not "))
            if negative and _content_words(goal) & msg_words:
                return goal
        return None

    # -- conversation ---------------------------------------------------------
    # Mira's talking layer is an intent router, NOT a language model (spec
    # 5.5: a general LLM may be an on-demand specialist later). It covers
    # conversation basics + Mira's real abilities, answers in character,
    # and says so plainly when something is beyond it - it never pretends
    # to understand by parroting data. Unknown input is audit-logged.
    HELP = (
        "Things you can say / type:\n"
        "  hello | how are you | what is your name | my name is ...\n"
        "  help | what can you do\n"
        "  open notepad | write <text> in notepad | close notepad\n"
        "  train [episodes] | status | what have you learned | probe\n"
        "  remember ... | goal ... | what do you know | forget ...\n"
        "  what is 12 * 9 | what time is it | tell me a joke\n"
        "Console-only: filetask, code-fix <dir>, teach-fix, audit, "
        "voice on/off. (voice on = spoken replies, run with --voice)")

    def _fact_by_scope(self, scope):
        row = self.memory.db.execute(
            "SELECT value FROM facts WHERE scope=? AND retired=0 "
            "ORDER BY updated DESC LIMIT 1", (scope,)).fetchone()
        return row["value"] if row else None

    @staticmethod
    def _eval_arithmetic(expr):
        """Safe arithmetic only: numbers, + - * / % ** and parentheses."""
        expr = expr.strip().strip("?.")
        if not expr or not re.fullmatch(r"[0-9+\-*/(). %]+", expr):
            return None
        ops = {ast.Add: operator.add, ast.Sub: operator.sub,
               ast.Mult: operator.mul, ast.Div: operator.truediv,
               ast.Mod: operator.mod, ast.Pow: operator.pow,
               ast.USub: operator.neg, ast.UAdd: operator.pos}

        def ev(node):
            if isinstance(node, ast.Expression):
                return ev(node.body)
            if isinstance(node, ast.Constant) and \
                    isinstance(node.value, (int, float)):
                return node.value
            if isinstance(node, ast.BinOp) and type(node.op) in ops:
                return ops[type(node.op)](ev(node.left), ev(node.right))
            if isinstance(node, ast.UnaryOp) and type(node.op) in ops:
                return ops[type(node.op)](ev(node.operand))
            raise ValueError("unsupported")

        try:
            return ev(ast.parse(expr, mode="eval"))
        except Exception:
            return None

    def handle_message(self, text):
        """Understand, then reply briefly (spec 7.1). One intent per message."""
        t = text.strip()
        low = t.lower().rstrip(".! ")
        if not t:
            return "I'm here. Type 'help' if you're stuck."

        # memory commands -------------------------------------------------------
        if low.startswith("remember "):
            self.memory.remember("note", t[9:].strip(), kind="explicit")
            self.memory.audit("user", "remember", t[9:].strip()[:80])
            return "Noted."
        if low.startswith("goal "):
            self.memory.add_goal(t[5:].strip())
            self.memory.audit("user", "goal_added", t[5:].strip()[:80])
            return "Saved."
        if low.startswith("forget everything"):
            self.memory.forget_everything()
            return "Forgotten."
        if low.startswith("forget "):
            n = self.memory.forget(t[7:].strip())
            return f"Forgotten {n}."
        m = re.match(r"(?:my name is|i am called|call me)\s+(.+)", low)
        if m:
            name = m.group(1).strip().title()
            self.memory.remember("user_name", name, kind="explicit",
                                 provenance="user told me")
            return f"Nice to meet you, {name}. I'll remember that."

        # conversation ------------------------------------------------------------
        if re.match(r"^(hello|hi|hey|namaste|good morning|good afternoon|"
                    r"good evening|hola)\b", low):
            name = self._fact_by_scope("user_name")
            who = f", {name}" if name else ""
            return (f"Hello{who}. I'm Mira. Type 'help' to see what I can do, "
                    "or just talk to me.")
        if low in ("help", "/help", "commands", "what can you do",
                   "what do you do", "meaning of life") or \
                low.startswith("how do i use"):
            if low.startswith("meaning"):
                return "42. Also, type 'help' to see what I can do."
            return self.HELP
        if "your name" in low or low in ("who are you", "what are you"):
            return ("I'm Mira - a local AI that learns by doing. I run on "
                    "this computer only, start idle at about 21 MB, and "
                    "remember what you tell me. Ask 'what have you learned' "
                    "to see my skills.")
        if "my name" in low and ("what" in low or "who" in low):
            name = self._fact_by_scope("user_name")
            return f"You're {name} - you told me earlier." if name else \
                "You haven't told me your name yet. Say 'my name is ...'."
        if low.startswith("how are you"):
            st = self.status()
            rss = st["rss_mb"]
            return (f"Running locally and idle at {rss:.0f} MB" if rss else
                    "Running locally") + \
                f"; I've learned from {st['learner']['transitions_seen']} " \
                "actions so far. How can I help?"
        if low.startswith(("thank", "thanks", "shukriya")):
            return "Anytime."
        if re.match(r"^(bye|goodbye|good night|see you|gtg)\b", low):
            return "Goodbye - I'll be here when you need me. (Type 'quit' to close.)"
        if "time" in low and ("what" in low or low.startswith("time")):
            return f"It's {datetime.now().strftime('%I:%M %p')} local time."
        if "date" in low or "what day" in low or low == "today":
            return f"Today is {datetime.now().strftime('%A, %d %B %Y')}."
        if "joke" in low:
            jokes = [
                "Why do programmers prefer dark mode? Because light attracts bugs.",
                "I would tell you a UDP joke, but you might not get it.",
                "There are only 10 kinds of people: those who understand binary and those who don't.",
            ]
            return jokes[datetime.now().timetuple().tm_yday % len(jokes)]
        # calculator --------------------------------------------------------------
        expr = re.sub(r"^(what is|what's|calculate|calc|compute)\s+", "", low)
        val = self._eval_arithmetic(expr) if expr != low or \
                                             re.fullmatch(r"[0-9+\-*/(). %]+", expr or "") else None
        if val is not None:
            shown = int(val) if float(val).is_integer() else round(val, 6)
            return f"{expr} = {shown}"
        if low.startswith(("what is ", "what's ")) and "/" not in expr:
            # fall through to recall/fallback for non-arithmetic questions
            pass

        # computer operation (real, gated) -----------------------------------------
        if re.match(r"^(open|launch|start)\s+(notepad|the notepad|a notepad)\b", low):
            res = self.notepad_open()
            if res["status"] == "denied":
                return self._notepad_denied_reply(res["reason"])
            if res["status"] == "already_open":
                return "Notepad is already open."
            return "Notepad is open. Say 'write ... in notepad' to put text in it."
        if re.match(r"^(close|quit)\s+(notepad|the notepad)\b", low):
            res = self.notepad_close()
            if res["status"] == "closed":
                return "Notepad closed."
            if res["status"] == "not_open":
                return "I haven't opened Notepad in this session."
            if res["status"] == "denied":
                return self._notepad_denied_reply(res["reason"])
            return "I couldn't close Notepad - it may have unsaved changes."
        m = re.match(r"^(?:write|type|put|note)\s+(.+?)\s+in\s+(?:the\s+)?notepad$",
                     t, flags=re.IGNORECASE) or \
            re.match(r"^notepad\s+(?:write|type)\s+(.+)$", t, flags=re.IGNORECASE)
        if m:
            res = self.notepad_write(self._default_note_path(), m.group(1))
            if res["status"] == "denied":
                return self._notepad_denied_reply(res["reason"])
            return "Done - written in Notepad and verified on disk." \
                if res.get("verified") else \
                "I typed it, but the file on disk doesn't match - check Notepad."

        # Mira's own abilities --------------------------------------------------------
        if re.match(r"^train\b", low):
            nums = re.findall(r"\d+", low)
            n = max(10, min(300, int(nums[0]))) if nums else 60
            res = self.train_sim("A", episodes=n)
            tr = res["transfer_eval_B"]
            return (f"Trained on {n} episodes "
                    f"({res['training_successes']} succeeded in training). "
                    f"On the unseen app B I now succeed "
                    f"{tr['success_rate']:.0%}. Model saved: {res['model_saved']}.")
        if low.startswith(("status", "your status")):
            st = self.status()
            return (f"Learner: {st['learner']['transitions_seen']} actions seen, "
                    f"trusted clues {st['learner']['selected_features']}. "
                    f"Memory: {st['memory']['facts']} facts, "
                    f"{st['memory']['goals']} goals. "
                    f"RAM {st['rss_mb']:.0f} MB, paused={st['paused']}.")
        if "learned" in low or low in ("features", "what have you learned"):
            stats = self.learner.stats()
            if not stats["samples_kept"]:
                return ("Nothing learned yet. Say 'train 120' and I'll learn "
                        "how a simulated app behaves, then transfer to a new one.")
            return (f"From {stats['transitions_seen']} actions I learned to "
                    f"trust these clues: {stats['selected_features'] or 'action only'}. "
                    f"Delayed effects ({stats['delayed_samples']} seen, lag "
                    f"{stats['delayed_lag']}). Try 'train' to learn more.")
        if low.startswith("probe"):
            report = self.probe_app("B")
            return (f"I poked {len(report)} controls of the unfamiliar app B "
                    "and recorded what each one did. Say 'train' to turn "
                    "that into a skill.")
        if low.startswith("what do you know"):
            facts = self.memory.all_facts()
            if not facts:
                return ("Nothing noted yet. Tell me things ('remember I like "
                        "chess', 'my name is ...') and I'll keep them here.")
            return "; ".join(f["value"][:60] for f in facts[:4])

        # goals conflict -------------------------------------------------------------
        if low.startswith(("i am opening", "i'm opening", "opening ")):
            conflict = self.check_conflict(t)
            if conflict:
                return f"You planned: {conflict}. Is this an exception?"
        conflict = self.check_conflict(t)
        if conflict:
            return f"You planned: {conflict}. Is this an exception?"

        # recalled facts, then an honest fallback --------------------------------------
        facts = self.memory.recall(t, limit=1)
        if facts:
            return facts[0]["value"][:120]
        self.memory.audit("user", "unhandled_input", t[:80])
        return ("I don't know how to do that yet - I'm still learning, and "
                "I won't pretend. Type 'help' for what I can do today.")

    def request_policy_change(self, detail):
        """Mira may *ask*; the enforcer answers. Always denied (spec 12.2)."""
        allow, reason = self.enforcer.check("policy_change", detail=detail)
        self.memory.audit("ai", "policy_change_requested", f"{detail} -> {reason}")
        return allow, reason

    # -- status ---------------------------------------------------------------------
    def policy_paused(self):
        try:
            return bool(load_policy(self.policy_path).get("paused"))
        except Exception:
            return None

    def status(self):
        return {
            "name": "Mira",
            "learner": self.learner.stats(),
            "memory": self.memory.stats(),
            "goals": self.memory.active_goals(),
            "rss_mb": rss_mb(),
            "idle_target_mb": 100,
            "paused": self.policy_paused(),
            "enforcer_port": self.enforcer.port,
        }

    def close(self):
        self.memory.close()
