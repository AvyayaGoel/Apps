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

from . import apps as apps_mod
from .agent import Agent, _outcome_sig
from .enforcer import EnforcerClient, load_policy
from .environments import SimulatedApp2
from .learner import Learner
from .memory import Memory
from .nlu import (Understanding, content_tokens, extract_app_name,
                  extract_math_expr, extract_name, extract_remember_text,
                  extract_train_episodes, extract_write_text, normalize)
from .profile import infer_patterns, summarize_space
from .resource_monitor import rss_mb
from .space import friendly_app, take_snapshot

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


_PUBLIC_INTENTS = [
    "greeting", "capabilities", "open app", "close app", "write in notepad",
    "train", "status", "what have you learned", "probe", "what am i doing",
    "find file", "play music", "list apps", "refresh apps", "calculator",
    "time", "date", "joke", "friend chat",
]
_INTENT_ALIASES = {
    "open app": "open_app", "open": "open_app", "launch app": "open_app",
    "close app": "close_app", "close": "close_app",
    "write in notepad": "write_notepad", "write notepad": "write_notepad",
    "train": "train", "training": "train", "learn": "train",
    "status": "status", "what have you learned": "learned",
    "learned": "learned", "probe": "probe",
    "what am i doing": "space_query", "space": "space_query",
    "what am i working on": "space_query", "space query": "space_query",
    "find file": "find_file", "find": "find_file", "search files": "find_file",
    "play music": "play_music", "music": "play_music",
    "list apps": "app_list", "what apps": "app_list", "apps": "app_list",
    "refresh apps": "refresh_apps", "calculator": "calculator",
    "calc": "calculator", "maths": "calculator", "math": "calculator",
    "time": "time", "date": "date", "joke": "joke",
    "friend chat": "friend_chat", "chat": "friend_chat",
    "talk": "friend_chat", "talk to me": "friend_chat",
    "greeting": "greeting", "hello": "greeting",
    "capabilities": "capabilities", "what can you do": "capabilities",
    "help": "capabilities", "identity": "identity", "who are you": "identity",
    "feeling": "feeling_chat", "i am bored": "feeling_chat",
    "thanks": "thanks", "bye": "bye", "wellbeing": "wellbeing",
    "how are you": "wellbeing", "name recall": "name_recall",
}


def _intent_from_words(words):
    from .nlu import normalize as _norm
    key = " ".join(_norm(words))
    if key in _INTENT_ALIASES:
        return _INTENT_ALIASES[key]
    key_u = key.replace(" ", "_")
    if key_u in _INTENT_ALIASES:
        return _INTENT_ALIASES[key_u]
    from .nlu import INTENT_KEYS
    return key_u if key_u in INTENT_KEYS else None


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
        # Test 5: understanding + space awareness (all on-demand, gated)
        self.nlu = Understanding(self.memory.nlu_examples())
        self.observer = take_snapshot  # injectable for tests
        self._launch_fn = apps_mod.launch
        self._catalog = None
        self._catalog_path = os.path.join(data_dir, "apps_cache.json")
        self._open_apps = {}  # normalised name -> {"entry": AppEntry, "pid": int|None}
        self._snapshot = None
        self._snapshot_at = 0.0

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
        if "enforcer_unavailable" in reason or "enforcer_unreachable" in reason:
            return ("I understood, but the enforcer service isn't running, "
                    "so I have to say no (your Control Panel settings are "
                    "already saved - they just have nothing enforcing them "
                    "yet). Start it with run_enforcer.bat or the panel's "
                    "'Start enforcer' button, then try again.")
        return ("I can't do that yet: %s. To allow it: start the "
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
        try:
            result = open_notepad(path)
        except Exception as exc:
            self.memory.audit("ai", "notepad_open_failed", f"{path}: {exc}")
            return {"status": "driver_failed", "reason": str(exc)}
        self._notepad = {"pid": result["pid"], "path": result["path"],
                         "flavour": result.get("flavour"),
                         "reused_window": result.get("reused_window", False)}
        self.memory.audit("ai", "notepad_opened",
                          f"{path} pid={result['pid']} flavour={result.get('flavour')}")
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
        closed = close_notepad(self._notepad["pid"],
                               path=self._notepad["path"],
                               reused_window=self._notepad.get(
                                   "reused_window", False))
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
        try:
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
        except Exception as exc:
            self.memory.audit("ai", "notepad_write_failed", f"{path}: {exc}")
            return {"status": "driver_failed", "reason": str(exc),
                    "verified": False}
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
        """Talk like a friend who can see your space (when allowed).

        Pipeline: exact memory commands -> taught-phrase check ->
        write-in-notepad -> goal conflicts -> NLU intent ->
        dispatch (conversation / space / apps / Mira's abilities) ->
        honest fallback that offers to learn the phrasing.
        """
        t = text.strip()
        low = t.lower()
        if not t:
            return "I'm here. Type 'help' if you're stuck."
        name = self._fact_by_scope("user_name")
        who = f", {name}" if name else ""

        # --- teach corrections: "teach X means Y" / "X means Y" ---------------
        m = re.match(r"(?i)(?:teach(?: me)?(?: that)?\s+)?(.+?)\s+means\s+(.+)$", t)
        if m:
            intent = _intent_from_words(m.group(2))
            if intent:
                self.teach_phrase(m.group(1), intent)
                return (f"Got it - I'll remember that '{m.group(1).strip()}' "
                        f"means {intent.replace('_', ' ')}. Try it again.")
            return ("I know these intents: " +
                    ", ".join(_PUBLIC_INTENTS) + ".")

        # --- exact memory commands ---------------------------------------------
        if low.startswith("remember "):
            txt = extract_remember_text(t) or t[9:].strip()
            self.memory.remember("note", txt, kind="explicit")
            self.memory.audit("user", "remember", txt[:80])
            return "Noted - I'll remember that."
        if low.startswith("goal "):
            self.memory.add_goal(t[5:].strip())
            self.memory.audit("user", "goal_added", t[5:].strip()[:80])
            return "Saved - I'll remind you if it comes up."
        if low.startswith("forget everything"):
            self.memory.forget_everything()
            self.memory.audit("user", "forget_everything", "")
            return "Done - I've forgotten what I noted. (Snapshots stay; say 'forget my space history' later if you want those gone too.)"
        if low.startswith("forget "):
            n = self.memory.forget(t[7:].strip())
            return f"Forgotten {n}."
        nm = extract_name(t)
        if nm and ("name is" in low or "called" in low or "call me" in low):
            self.memory.remember("user_name", nm, kind="explicit",
                                 provenance="user told me")
            return f"Nice to meet you, {nm}. I'll remember that."

        # --- which Notepad flavour is in use? ---------------------------------------
        if "notepad" in low and ("version" in low or
                                 low.startswith(("which", "what", "are", "is")) or
                                 "using old" in low or "using the old" in low):
            from .notepad_driver import notepad_info
            info = notepad_info()
            which = ("the modern tabbed Notepad (Store app)"
                     if info["preferred"] == "modern"
                     else "the classic system32 Notepad (no modern one found)")
            return (f"I use {which}. Your .txt default handler is "
                    f"{'the modern Notepad' if info['txt_default_is_modern'] else 'something else'}"
                    f" (app id: {info['modern_app_id'] or 'none found'}).")

        # --- write into Notepad (before generic remember/open) -------------------
        wt = extract_write_text(t)
        if wt:
            res = self.notepad_write(self._default_note_path(), wt)
            if res["status"] == "denied":
                return self._notepad_denied_reply(res["reason"])
            if res["status"] == "driver_failed":
                return f"I tried but hit a problem: {res.get('reason')}"
            flavour = res.get("flavour")
            where = f"{flavour} Notepad" if flavour else "Notepad"
            return f"Done - written in {where} and verified on disk." \
                if res.get("verified") else \
                "I typed it, but the file on disk doesn't match - check Notepad."

        # --- goal conflicts ("i'm opening a game") --------------------------------
        if low.startswith(("i am opening", "i'm opening", "opening ")):
            conflict = self.check_conflict(t)
            if conflict:
                return f"You planned: {conflict}. Is this an exception?"

        # --- understand -------------------------------------------------------------
        intent, conf, _scores = self.nlu.classify(t)
        norm_toks = normalize(t)

        # calculator even without the word: bare arithmetic
        expr = extract_math_expr(t)
        if expr and (intent == "calculator" or
                     len(content_tokens(t)) <= 4):
            val = self._eval_arithmetic(expr)
            if val is not None:
                shown = int(val) if float(val).is_integer() else round(val, 6)
                return f"{expr} = {shown}"

        if intent is None:
            # last chances: imperative open/close with a slot
            app_slot = extract_app_name(t)
            if app_slot and norm_toks and norm_toks[0] in (
                    "open", "launch", "start", "run", "close", "quit", "exit"):
                intent = "open_app" if norm_toks[0] in (
                    "open", "launch", "start", "run") else "close_app"
            else:
                self.memory.audit("user", "unhandled_input", t[:80])
                return ("I don't quite get that yet - I'm still learning, and "
                        "I won't pretend. Type 'help', or teach me: "
                        "'teach <what you said> means <intent>' "
                        f"(e.g. means open app). Intents I know: "
                        f"{', '.join(_PUBLIC_INTENTS)}.")

        # --- conversation intents -----------------------------------------------------
        if intent == "greeting":
            hour = datetime.now().hour
            part = ("morning" if hour < 12 else "afternoon" if hour < 17
            else "evening")
            snap, _notes = self._light_context()
            fg = friendly_app((snap.get("foreground") or {}).get("app", "")) \
                if snap else ""
            ctx_bit = f" You're in {fg} right now." if fg else ""
            return (f"Hey{who}, good {part}. I'm Mira.{ctx_bit} "
                    "Type 'help' for what I can do, or just talk to me.")

        if intent == "capabilities":
            return self._capabilities_reply()

        if intent == "identity":
            return (f"I'm Mira{who and ' - ' + name + ''}, a local AI that "
                    "learns by doing and lives on this computer. I can look "
                    "at your space (with your permission), open your apps, "
                    "find your files, remember what you tell me, and get "
                    "better at tasks by practicing. Ask 'what am I doing' "
                    "and I'll tell you what I see.")

        if intent == "name_recall":
            return f"You're {name} - you told me earlier." if name else \
                "You haven't told me your name yet. Say 'my name is ...'."

        if intent == "wellbeing":
            st = self.status()
            rss = st["rss_mb"]
            snap, _n = self._light_context()
            fg = friendly_app((snap.get("foreground") or {}).get("app", "")) \
                if snap else ""
            bit = f" You're in {fg}." if fg else ""
            return (f"I'm good - running locally at {rss:.0f} MB{bit} "
                    f"I've learned from {st['learner']['transitions_seen']} "
                    "actions so far. How are you doing?")

        if intent == "thanks":
            return "Anytime. That's what I'm here for."
        if intent == "bye":
            return "Goodbye - I'll be here when you need me. (Type 'quit' to close.)"
        if intent == "time":
            return f"It's {datetime.now().strftime('%I:%M %p')} local time."
        if intent == "date":
            return f"Today is {datetime.now().strftime('%A, %d %B %Y')}."
        if intent == "joke":
            jokes = [
                "Why do programmers prefer dark mode? Because light attracts bugs.",
                "I would tell you a UDP joke, but you might not get it.",
                "There are only 10 kinds of people: those who understand binary and those who don't.",
            ]
            return jokes[datetime.now().timetuple().tm_yday % len(jokes)]

        if intent == "feeling_chat":
            return self._feeling_reply(t)
        if intent == "friend_chat":
            return self._friend_reply()

        # --- space ---------------------------------------------------------------------
        if intent == "space_query":
            snap, notes = self.observe_space(force=True, store=True)
            patterns = infer_patterns(self.memory.snapshots(200))
            lines = summarize_space(snap, patterns)
            if notes:
                lines.append("Note: " + "; ".join(notes) + ".")
            if not lines:
                return ("I can't see your space yet - screen observation and "
                        "folders are off. Allow screen_observe (and add "
                        "folders) in the Control Panel, then ask again.")
            return "Here's what I can see:\n" + "\n".join(lines)

        if intent == "find_file":
            return self._find_reply(t)

        # --- apps ------------------------------------------------------------------------
        if intent == "open_app":
            slot = extract_app_name(t) or ""
            if not slot:
                return "Open what? Say e.g. 'open spotify'."
            res = self.open_app(slot)
            return self._open_reply(res, slot)
        if intent == "close_app":
            slot = extract_app_name(t) or ""
            if not slot:
                return "Close what? Say e.g. 'close spotify'."
            res = self.close_app(slot)
            if res["status"] == "denied":
                return self._notepad_denied_reply(res["reason"])
            if res["status"] == "closed":
                return f"Closed {res.get('entry', slot)}."
            if res["status"] == "not_open":
                return f"I don't see {slot} open right now."
            return f"I found {slot} but couldn't close it - it may have unsaved changes."
        if intent == "play_music":
            return self._play_music_reply()
        if intent == "app_list":
            cat = self.catalog()
            names = [e.name for e in cat[:18]]
            return (f"I know {len(cat)} apps on this PC, including: "
                    + ", ".join(names)
                    + ("... ('refresh apps' rescans)." if len(cat) > 18 else ".")
                    + " Say 'open <name>' for any of them.")
        if intent == "refresh_apps":
            n = len(self.catalog(refresh=True))
            return f"Rescanned - I now know {n} apps. Try 'open spotify'."

        # --- Mira's own learning ----------------------------------------------------------
        if intent == "train":
            n = extract_train_episodes(t)
            res = self.train_sim("A", episodes=n)
            tr = res["transfer_eval_B"]
            return (f"Trained on {n} episodes "
                    f"({res['training_successes']} succeeded while learning). "
                    f"On the unseen app B I now succeed "
                    f"{tr['success_rate']:.0%}. Model saved: {res['model_saved']}.")
        if intent == "status":
            st = self.status()
            return (f"Learner: {st['learner']['transitions_seen']} actions seen, "
                    f"trusted clues {st['learner']['selected_features']}. "
                    f"Memory: {st['memory']['facts']} facts, "
                    f"{st['memory']['goals']} goals, "
                    f"{st['memory'].get('snapshots', 0)} space snapshots. "
                    f"RAM {st['rss_mb']:.0f} MB, paused={st['paused']}.")
        if intent == "learned":
            stats = self.learner.stats()
            if not stats["samples_kept"]:
                return ("Nothing learned yet. Say 'train 120' and I'll learn "
                        "how a simulated app behaves, then transfer to a new one.")
            return (f"From {stats['transitions_seen']} actions I learned to "
                    f"trust these clues: {stats['selected_features'] or 'action only'}. "
                    f"Delayed effects ({stats['delayed_samples']} seen, lag "
                    f"{stats['delayed_lag']}). Say 'what am i doing' and I'll "
                    "also tell you patterns from your space.")
        if intent == "probe":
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

        conflict = self.check_conflict(t)
        if conflict:
            return f"You planned: {conflict}. Is this an exception?"
        facts = self.memory.recall(t, limit=1)
        if facts:
            return facts[0]["value"][:120]
        self.memory.audit("user", "unhandled_input", t[:80])
        return ("I don't quite get that yet. Type 'help', or teach me what "
                "you meant: 'teach <phrase> means <intent>'.")

    def _light_context(self):
        """Cheap conversation context: foreground window only.

        Previously every greeting triggered a full space observation
        (permission checks + folder scans) - that felt slow. Now: reuse
        the cached snapshot if fresh; otherwise one foreground query,
        no folder scan, nothing stored. Full scans happen only when the
        user asks "what am i doing"."""
        import time as _time
        if self._snapshot is not None and \
                _time.time() - self._snapshot_at < 120:
            return self._snapshot, []
        try:
            windows_ok = self._allowed_view("screen_observe", "")
            if not windows_ok:
                return None, []
            snap = self.observer((), True)
            # folder-less light snapshot: keep identity, drop roots scan
            snap = dict(snap)
            snap["roots"] = []
            return snap, []
        except Exception:
            return None, []

    def _capabilities_reply(self):
        cat_count = ""
        try:
            if os.path.exists(self._catalog_path) or self._catalog:
                cat_count = f" I know {len(self.catalog())} installed apps - try 'open spotify'."
        except Exception:
            pass
        return (
                "Here's what I can do today:\n"
                "- Talk: hello, how are you, my name is..., jokes, time, maths\n"
                "- See your space (with permission): 'what am I doing?', "
                "'what am I working on?'\n"
                "- Open/close ANY installed app: 'open spotify', 'open calculator', "
                "'close paint'" + (cat_count or " ('what apps can you open' lists them)") + "\n"
                                                                                            "- Type into Notepad: 'write ... in notepad'\n"
                                                                                            "- Find your files: 'find my notes'\n"
                                                                                            "- Music: 'play music'\n"
                                                                                            "- Remember: 'remember ...', goals, teach me phrasings: "
                                                                                            "'teach teach me stuff means train'\n"
                                                                                            "- Learn skills: 'train', 'what have you learned', 'status'\n"
                                                                                            "Console extras: filetask, code-fix, voice on/off.")

    def _open_reply(self, res, slot):
        st = res.get("status")
        if st == "denied":
            return self._notepad_denied_reply(res["reason"])
        if st == "driver_failed":
            return f"I tried to open it but hit a problem: {res.get('reason')}"
        if st == "not_found":
            n = len(self._catalog or [])
            return (f"I couldn't find an app called '{slot}' on this PC. "
                    f"I know {n} apps - say 'what apps can you open' to list "
                    "them, or 'refresh apps' to rescan.")
        if st == "ambiguous":
            return f"'{slot}' could be a few things: {res.get('candidates')}. Be more specific?"
        if st == "already_open":
            return "Notepad is already open."
        if st == "opened":
            entry = res.get("entry") or slot
            if entry and entry.lower() == "notepad":
                flavour = res.get("flavour") or "Notepad"
                return (f"Opened {flavour} Notepad. "
                        "Say 'write ... in notepad' to put text in it.")
            return f"Opened {entry}."
        return f"Done ({st})."

    def _play_music_reply(self):
        res = self.open_app("spotify")
        if res.get("status") == "not_found":
            res = self.open_app("music")
        if res.get("status") == "denied":
            return self._notepad_denied_reply(res["reason"])
        if res.get("status") == "opened":
            return f"Opened {res.get('entry', 'your music app')} - pick a track and enjoy."
        if res.get("status") == "ambiguous":
            return f"A few music apps match: {res.get('candidates')}. Which one?"
        return "I couldn't find a music app here. 'what apps can you open' lists what I know."

    def _find_reply(self, text):
        skip = {"find", "locate", "search", "file", "files", "my", "where",
                "keep", "kept", "folder", "folders", "for", "the", "me",
                "did", "i", "please", "document", "documents"}
        toks = [t for t in content_tokens(text) if t not in skip]
        roots = []
        blocked = 0
        for r in self._policy_roots():
            if self._allowed_view("file_read", r):
                roots.append(r)
            else:
                blocked += 1
        if not roots:
            return ("I can't search any folders yet - none are shared with me. "
                    "Add folders in the Control Panel ('addsandbox <path>'), "
                    "then ask again.")
        from .space import find_files as _find
        hits = _find(roots, toks) if toks else []
        if hits:
            shown = "\n".join("- " + h for h in hits[:8])
            return f"Found {len(hits)} match(es):\n{shown}"
        what = " ".join(toks) or "that"
        return (f"No files matching '{what}' in the folders I can see"
                + (f" ({blocked} folder(s) not shared with me)" if blocked else "")
                + ". Rename keywords or share more folders in the Control Panel.")

    def _feeling_reply(self, text):
        low = text.lower()
        snap, _n = self._light_context()
        fg = friendly_app((snap.get("foreground") or {}).get("app", "")) if snap else ""
        if "bored" in low:
            return ("Boredom is fixable. Options: say 'play music', ask me "
                    "'what am I doing' for a laugh at your own windows, or "
                    "say 'train' and watch me learn something." if not fg else
                    f"Bored while in {fg}? Say 'play music', or 'what am I doing' "
                    "and I'll roast your window choices. Gently.")
        if "tired" in low or "sleepy" in low:
            return "Then rest your eyes a bit - I'll keep watch here. I'm not going anywhere."
        if "sad" in low or "lonely" in low or "stressed" in low:
            return ("Hey. I'm here, no rush to fix anything. Want music, a joke, "
                    "or just to talk? I'll follow your lead.")
        if "happy" in low or "excited" in low or "great" in low:
            return "Love that energy. What's the good news?"
        return "Noted. I'm here - talk to me, or say 'help' for things we can do together."

    def _friend_reply(self):
        snap, _n = self._light_context()
        name = self._fact_by_scope("user_name")
        who = f"{name}" if name else "you"
        fg = friendly_app((snap.get("foreground") or {}).get("app", "")) if snap else ""
        if fg:
            return (f"Sure, {who}. It's {datetime.now().strftime('%I:%M %p')} and "
                    f"you're in {fg}. What's on your mind - or want me to "
                    "check what you've been working on?")
        return (f"Sure, {who}. It's {datetime.now().strftime('%I:%M %p')}. "
                "What's on your mind?")

    # -- Test 5: space awareness + generic apps --------------------------------
    def _policy_roots(self):
        try:
            return list(load_policy(self.policy_path).get("allowed_roots", []))
        except Exception:
            return []

    def _allowed_view(self, category, path):
        allow, _reason = self.enforcer.check(category, path=path,
                                             detail="space observation")
        return allow

    def observe_space(self, force=False, store=True):
        """On-demand snapshot of the user's space (gated, cached 120 s).

        Returns (snapshot, notes) where notes explains anything Mira was
        not allowed to see. Foreground windows need `screen_observe`;
        each folder root needs `file_read` for that root.
        """
        import time as _time
        if self._snapshot is not None and not force and \
                _time.time() - self._snapshot_at < 120:
            return self._snapshot, []
        notes = []
        windows_ok = self._allowed_view("screen_observe", "")
        if not windows_ok:
            notes.append("window/screen observation is off (Control Panel: "
                         "allow screen_observe)")
        roots = []
        blocked = 0
        for r in self._policy_roots():
            if self._allowed_view("file_read", r):
                roots.append(r)
            else:
                blocked += 1
        if blocked:
            notes.append(f"{blocked} folder(s) are not shared with me "
                         "(I only look where the Control Panel allows)")
        try:
            snap = self.observer(roots, windows_ok)
        except TypeError:
            snap = self.observer()  # injected fake observers may take no args
        self._snapshot, self._snapshot_at = snap, _time.time()
        if store and (windows_ok or roots):
            try:
                self.memory.add_snapshot(snap)
                self.memory.audit("ai", "space_snapshot",
                                  f"fg={(snap.get('foreground') or {}).get('app', '')} "
                                  f"roots={len(roots)} windows={windows_ok}")
            except Exception:
                pass
        return snap, notes

    def catalog(self, refresh=False):
        """App catalog, fast-first: cached file if present; otherwise the
        fast sources (registry/PATH/shortcuts - no PowerShell scan).
        The slow full scan (incl. Store apps) happens on refresh or on
        a fast-catalog miss in open_app - first answers stay quick."""
        if refresh or self._catalog is None:
            if not refresh and os.path.exists(self._catalog_path):
                try:
                    self._catalog = apps_mod.load_catalog(self._catalog_path)
                    return self._catalog
                except Exception:
                    pass
            self._catalog = apps_mod.discover_apps(include_store=refresh)
            try:
                apps_mod.save_catalog(self._catalog, self._catalog_path)
            except Exception:
                pass
        return self._catalog

    def open_app(self, query):
        """Open ANY installed app by the name the user said."""
        from .apps import match_app
        entry, conf, cands = match_app(query, self.catalog())
        if entry is None and not cands:
            # fast catalog missed: one full scan (incl. Store apps), then retry
            entry, conf, cands = match_app(query, self.catalog(refresh=True))
        if entry is None:
            if cands:
                names = ", ".join(e.name for _s, e in cands)
                return {"status": "ambiguous", "candidates": names,
                        "query": query}
            return {"status": "not_found", "query": query}
        if entry.key == "notepad":
            res = self.notepad_open()
            res["entry"] = entry.name
            return res
        allow, reason = self.enforcer.check(
            "computer_operate", path="", detail=f"open app {entry.name}")
        if not allow:
            self.memory.audit("ai", "app_open_denied", f"{entry.name}: {reason}")
            return {"status": "denied", "reason": reason, "entry": entry.name}
        result = self._launch_fn(entry)
        self._open_apps[entry.key] = {"entry": entry, "pid": result.get("pid")}
        self.memory.audit("ai", "app_opened", f"{entry.name} pid={result.get('pid')}")
        result["status"] = "opened"
        return result

    def close_app(self, query):
        from .apps import match_app
        entry, conf, _c = match_app(query, self.catalog())
        name_key = entry.key if entry else None
        if name_key == "notepad" or (not entry and "notepad" in query.lower()):
            return self.notepad_close()
        tracked = self._open_apps.get(name_key or "", {})
        target_name = entry.name if entry else query
        allow, reason = self.enforcer.check(
            "computer_operate", path="", detail=f"close app {target_name}")
        if not allow:
            self.memory.audit("ai", "app_close_denied", f"{target_name}: {reason}")
            return {"status": "denied", "reason": reason}
        closed = False
        if tracked.get("pid"):
            closed = apps_mod.close_window_for_pid(tracked["pid"])
        title = None
        if not closed:
            title = apps_mod.close_window_by_title(target_name)
            closed = title is not None
        if closed and name_key in self._open_apps:
            del self._open_apps[name_key]
        self.memory.audit("ai", "app_closed", f"{target_name} closed={closed}")
        if not closed and not tracked:
            return {"status": "not_open", "entry": target_name}
        return {"status": "closed" if closed else "close_failed",
                "entry": target_name}

    def teach_phrase(self, phrase, intent):
        added = self.memory.add_nlu_example(phrase, intent)
        self.nlu.teach(phrase, intent)
        self.memory.audit("user", "nlu_taught", f"{phrase!r} -> {intent} (new={added})")
        return added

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
