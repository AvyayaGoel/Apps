"""Environments for Test 4 experiments.

1. ``SimulatedApp2`` - like Tests 1-3's pretend GUI, but deliberately
   nastier, because Tests 1-3's next-steps asked for exactly these:
   * widget **colour is randomised every episode** and outcomes do not
     depend on it (an irrelevant clue Mira must learn to ignore);
   * submit **fails transiently 15%** of valid attempts ("flake") - one
     failure must not become a rule;
   * clicking the secondary button starts an **asynchronous save** whose
     effect (``saved=True``) only appears **2 steps later**;
   * variant ``C`` swaps behaviour vs. styling (the button that *looks*
     primary behaves as secondary) - the changed-rules adaptation test.

   Same abstract rules across A and B; labels, ids, order and colours differ.

2. ``FileSandbox`` - a **real filesystem** environment. Episodes create,
   rename and write real files in a sandbox directory, and success is
   verified by reading the files back, not by trusting the env's reward.
   Actions are abstract (``rename_tmp``, ``write_greet``) over features
   that use extensions/content classes, never file names, so a skill
   learned on one set of names can transfer to another set (Experiment H).

Both expose: reset(goal) -> obs, observe(), actions() -> [Action],
feature_dict(action) -> dict, step(action) ->
(obs, delta_dict, reward, done, info), goal_reached_state(state).
"""

from __future__ import annotations

import os
import random
import shutil
from dataclasses import dataclass


@dataclass(frozen=True)
class Widget:
    wid: str
    wtype: str  # textfield | button | checkbox
    label: str  # distractor - differs A vs B
    enabled: bool = True
    is_primary: bool = False
    colour: str = "grey"  # distractor - randomised per episode


@dataclass(frozen=True)
class Action:
    verb: str  # click | type | wait | rename_tmp | write_greet ...
    wid: str = ""  # widget id, or "" for non-widget actions

    @property
    def sig(self):
        return f"{self.verb}|{self.wid_type}|{self.wid_primary}"

    # filled in by the env's feature_dict via a side table (see SimulatedApp2)
    wid_type = "none"
    wid_primary = False


@dataclass
class Observation:
    app: str
    widgets: tuple
    state: dict

    def widget(self, wid):
        for w in self.widgets:
            if w.wid == wid:
                return w
        return None


GOALS = {
    "submit_form": {"submitted": True},
    "save_draft": {"saved": True},
    "submit_and_save": {"submitted": True, "saved": True},
}


class SimulatedApp2:
    VARIANTS = {
        # app, textfield, checkbox, primary-styled label, secondary label
        "A": ("FormApp Alpha", "Name", "Agree", "Submit", "Save draft"),
        "B": ("PhotoApp Beta", "Caption", "Share", "Publish", "Store copy"),
        # C: same styling as A, but behaviour of the two buttons is swapped.
        "C": ("FormApp Alpha (updated)", "Name", "Agree", "Submit", "Save draft"),
    }
    COLOURS = ("red", "blue", "green", "grey", "black", "white")

    def __init__(self, variant="A", seed=7, flake_p=0.15):
        assert variant in self.VARIANTS
        self.variant = variant
        app, t_lab, c_lab, p_lab, s_lab = self.VARIANTS[variant]
        self.app = app
        self._labels = (t_lab, c_lab, p_lab, s_lab)
        self.rng = random.Random(seed)
        self.flake_p = flake_p
        self.reset("submit_form")

    # -- env interface ------------------------------------------------------
    def _make_widgets(self):
        t_lab, c_lab, p_lab, s_lab = self._labels
        pre = self.variant.lower()
        # Behavioural roles: in C the *styled-primary* button behaves as the
        # secondary (opens dialog / starts async save) and vice versa.
        styled_primary_behaviour = "secondary" if self.variant == "C" else "primary"
        widgets = [
            Widget(f"{pre}t", "textfield", t_lab, colour=self.rng.choice(self.COLOURS)),
            Widget(f"{pre}c", "checkbox", c_lab, colour=self.rng.choice(self.COLOURS)),
            Widget(f"{pre}p", "button", p_lab, is_primary=True,
                   colour=self.rng.choice(self.COLOURS)),
            Widget(f"{pre}s", "button", s_lab, is_primary=False,
                   colour=self.rng.choice(self.COLOURS)),
        ]
        if self.variant == "B":
            widgets = [widgets[3], widgets[2], widgets[1], widgets[0]]
        self._behaviour = {
            widgets[[w.is_primary for w in widgets].index(True)].wid: styled_primary_behaviour,
        }
        prim = next(w for w in widgets if w.is_primary)
        sec = next(w for w in widgets
                   if w.wtype == "button" and not w.is_primary)
        self._behaviour[prim.wid] = styled_primary_behaviour
        self._behaviour[sec.wid] = "primary" if styled_primary_behaviour == "secondary" else "secondary"
        return tuple(widgets)

    def reset(self, goal_name):
        self.goal_name = goal_name
        self.goal = dict(GOALS[goal_name])
        self.state = {"has_text": False, "checked": False, "dialog_open": False,
                      "submitted": False, "saved": False, "pending_save": False}
        self.steps = 0
        self._save_at = None
        self.widgets = self._make_widgets()
        return self.observe()

    def observe(self):
        return Observation(self.app, self.widgets, dict(self.state))

    def actions(self):
        out = [Action("wait", "")]
        for w in self.widgets:
            if not w.enabled:
                continue
            out.append(Action("click", w.wid))
            if w.wtype == "textfield":
                out.append(Action("type", w.wid))
        return out

    def feature_dict(self, obs, action):
        """All candidate clues. Which of these matter is Mira's problem."""
        w = obs.widget(action.wid) if action.wid else None
        return {
            "verb": action.verb,
            "wtype": w.wtype if w else "none",
            "is_primary": bool(w.is_primary) if w else False,
            "enabled": bool(w.enabled) if w else True,
            "label": w.label if w else "",
            "colour": w.colour if w else "",
            "app": obs.app,
            "has_text": obs.state.get("has_text", False),
            "checked": obs.state.get("checked", False),
            "dialog_open": obs.state.get("dialog_open", False),
            "pending_save": obs.state.get("pending_save", False),
            "saved": obs.state.get("saved", False),
            "submitted": obs.state.get("submitted", False),
        }

    def action_sig(self, obs, action):
        w = obs.widget(action.wid) if action.wid else None
        return (f"{action.verb}|{w.wtype if w else 'none'}|"
                f"{'P' if (w and w.is_primary) else '-'}")

    def goal_reached(self):
        return all(self.state.get(k) == v for k, v in self.goal.items())

    def step(self, action):
        self.steps += 1
        before = dict(self.state)
        error = None
        reward = -0.05
        w = next((x for x in self.widgets if x.wid == action.wid), None)

        if action.verb == "wait":
            pass
        elif w is None or not w.enabled:
            error = "unknown_or_disabled_widget"
        elif action.verb == "type":
            if w.wtype == "textfield" and not self.state["dialog_open"]:
                self.state["has_text"] = True
            elif self.state["dialog_open"]:
                error = "dialog_open_blocks_typing"
            else:
                error = "type_on_non_textfield"
        elif action.verb == "click":
            if w.wtype == "checkbox" and not self.state["dialog_open"]:
                self.state["checked"] = not self.state["checked"]
            elif w.wtype == "button":
                behaviour = self._behaviour[w.wid]
                if behaviour == "primary":
                    if self.state["dialog_open"]:
                        self.state["dialog_open"] = False
                    elif not self.state["has_text"]:
                        error = "validation_empty"
                    elif self.rng.random() < self.flake_p and not self.state["submitted"]:
                        error = "flake"  # transient - retrying works
                    else:
                        self.state["submitted"] = True
                else:  # secondary: dialog toggle + starts async save
                    if self.state["dialog_open"]:
                        self.state["dialog_open"] = False
                    else:
                        self.state["dialog_open"] = True
                        if not self.state["pending_save"] and not self.state["saved"]:
                            self.state["pending_save"] = True
                            self._save_at = self.steps + 2
            elif w.wtype == "textfield":
                error = "click_on_textfield_no_effect"

        # delayed effect matures at the *end* of the step it is due
        matured = None
        if self._save_at is not None and self.steps >= self._save_at:
            self.state["pending_save"] = False
            self.state["saved"] = True
            self._save_at = None
            matured = {"saved": True, "pending_save": False}

        if error:
            reward = -0.3
        delta = {k: v for k, v in self.state.items() if before.get(k) != v}
        if self.goal_reached():
            reward = 1.0
        info = {"error": error, "goal": self.goal_name,
                "matured": matured, "step": self.steps}
        return self.observe(), delta, reward, self.goal_reached(), info


# --------------------------------------------------------------------------
# Real-filesystem sandbox environment
# --------------------------------------------------------------------------

GREET_TEXT = "hello from mira"


class FileSandbox:
    """Real files in a real directory. Names differ per variant; the
    features (extensions, content class) do not."""

    VARIANTS = {
        "A": ("one.tmp", "two.tmp"),
        "B": ("alpha.tmp", "bravo.tmp", "charlie.tmp"),
    }
    ACTIONS = ("rename_tmp", "write_greet", "append_greet", "wait")

    def __init__(self, root, variant="A"):
        self.root = root
        self.variant = variant
        self.names = self.VARIANTS[variant]
        self.reset("organise")

    def reset(self, goal_name="organise"):
        self.goal_name = goal_name
        if os.path.isdir(self.root):
            shutil.rmtree(self.root)
        os.makedirs(self.root)
        for i, name in enumerate(self.names):
            with open(os.path.join(self.root, name), "w", encoding="utf-8") as f:
                f.write(f"draft {i}\n")
        self.steps = 0
        return self.observe()

    def _summary(self):
        files = sorted(os.listdir(self.root)) if os.path.isdir(self.root) else []
        greet = ""
        gp = os.path.join(self.root, "greet.txt")
        if os.path.exists(gp):
            with open(gp, encoding="utf-8", errors="replace") as f:
                greet = f.read()
        return {
            "has_tmp": any(f.endswith(".tmp") for f in files),
            "n_tmp": sum(1 for f in files if f.endswith(".tmp")),
            "greet_exists": os.path.exists(gp),
            "greet_has_hello": GREET_TEXT in greet.lower(),
            "greet_has_bang": greet.rstrip().endswith("!"),
            "n_files": len(files),
        }

    def observe(self):
        st = self._summary()
        st["submitted"] = bool(st["greet_has_hello"] and not st["has_tmp"])
        return Observation(f"FileSandbox{self.variant}", (), st)

    def actions(self):
        return [Action(v, "") for v in self.ACTIONS]

    def feature_dict(self, obs, action):
        d = dict(obs.state)
        d.update({"verb": action.verb, "wtype": "fileop", "is_primary": False,
                  "enabled": True, "label": "", "colour": "",
                  "app": obs.app})
        # keep the candidate feature set comparable with SimulatedApp2
        d.setdefault("has_text", d.pop("greet_has_hello", False))
        d.setdefault("checked", False)
        d.setdefault("dialog_open", False)
        d.setdefault("pending_save", False)
        d.setdefault("saved", False)
        return d

    def action_sig(self, obs, action):
        return f"{action.verb}|fileop|-"

    def goal_reached(self):
        return bool(self.observe().state.get("submitted"))

    def _read_text(self, name):
        p = os.path.join(self.root, name)
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8") as f:
            return f.read()

    def step(self, action):
        self.steps += 1
        before = self._summary()
        error = None
        reward = -0.05
        gp = os.path.join(self.root, "greet.txt")
        if action.verb == "rename_tmp":
            tmps = sorted(f for f in os.listdir(self.root) if f.endswith(".tmp"))
            if tmps:
                os.rename(os.path.join(self.root, tmps[0]),
                          os.path.join(self.root,
                                       tmps[0][: -len(".tmp")] + ".txt"))
            else:
                error = "no_tmp_to_rename"
        elif action.verb == "write_greet":
            with open(gp, "w", encoding="utf-8") as f:
                f.write(GREET_TEXT + "\n")
        elif action.verb == "append_greet":
            if os.path.exists(gp) and "!" not in self._read_text("greet.txt"):
                with open(gp, "a", encoding="utf-8") as f:
                    f.write("!\n")
            else:
                error = "append_not_applicable"
        elif action.verb == "wait":
            pass
        else:
            error = "unknown_action"
        if error:
            reward = -0.3
        after = self._summary()
        delta = {k: v for k, v in after.items() if before.get(k) != v}
        # expose the abstract goal flag in the same vocabulary as sim apps
        done = bool(after["greet_has_hello"] and not after["has_tmp"])
        if done:
            delta["submitted"] = True
            reward = 1.0
        return self.observe(), delta, reward, done, {"error": error,
                                                     "goal": self.goal_name}

    def verify_independently(self):
        """Check the real files from scratch (not via env reward)."""
        names = sorted(os.listdir(self.root))
        left_tmp = [n for n in names if n.endswith(".tmp")]
        greet_ok = False
        gp = os.path.join(self.root, "greet.txt")
        if os.path.exists(gp):
            with open(gp, encoding="utf-8") as f:
                greet_ok = GREET_TEXT in f.read().lower()
        return {"files": names, "leftover_tmp": left_tmp,
                "greet_ok": greet_ok,
                "success": greet_ok and not left_tmp}
