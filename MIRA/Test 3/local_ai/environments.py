"""Small controlled environments for the first learning experiments (Stage 3).

These simulate GUI applications: a set of widgets, observable state, and
hidden rules. The learner never sees the rules or the widget labels at the
abstract level - it only sees generic UI features (widget type, enabled,
is-primary, state flags), exactly the kind of perception described in
spec section 4.2.

Env A and Env B have *different app names, labels and widget ids* but the
*same abstract rules*. That is the transfer test (Experiment C): an
exact-memorisation learner cannot transfer, an abstract learner can.

Hidden rules (same in A and B):
  - typing into a textfield        -> has_text = True
  - clicking a checkbox            -> checked flips
  - clicking the secondary button  -> dialog_open = True
  - clicking the primary button:
      * textfield empty            -> validation error, no change
      * "agree" task and unchecked -> validation error, no change
      * otherwise                  -> submitted = True (goal for submit tasks)
  - clicking any button while a dialog is open closes it (except primary
    submit path above when the dialog is closed)
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Widget:
    wid: str
    wtype: str  # 'textfield' | 'button' | 'checkbox'
    label: str  # distractor: differs between env A and env B
    enabled: bool = True
    is_primary: bool = False


@dataclass(frozen=True)
class Action:
    verb: str  # 'click' | 'type'
    wid: str


@dataclass
class Observation:
    app: str
    widgets: tuple  # tuple[Widget, ...]
    state: dict = field(default_factory=dict)  # abstract state flags

    def widget(self, wid):
        for w in self.widgets:
            if w.wid == wid:
                return w
        return None

    def actions(self):
        out = []
        for w in self.widgets:
            if not w.enabled:
                continue
            out.append(Action("click", w.wid))
            if w.wtype == "textfield":
                out.append(Action("type", w.wid))
        return out


GOALS = {
    "submit_form": {"submitted": True},
    "open_settings": {"dialog_open": True},
    "agree_and_submit": {"submitted": True},
}


class SimulatedApp:
    """One simulated application. `variant` picks names/labels; rules identical."""

    VARIANTS = {
        # app name, textfield label, checkbox label, primary label, secondary label
        "A": ("FormApp Alpha", "Name", "Agree", "Submit", "Settings"),
        "B": ("PhotoApp Beta", "Caption", "Share", "Publish", "Preferences"),
    }

    def __init__(self, variant="A", require_check_for_submit=False):
        app, t_label, c_label, p_label, s_label = self.VARIANTS[variant]
        self.app = app
        prefix = variant.lower()
        # widget order/ids differ per variant on purpose
        if variant == "A":
            self._widgets = (
                Widget(f"{prefix}1", "textfield", t_label),
                Widget(f"{prefix}2", "checkbox", c_label),
                Widget(f"{prefix}3", "button", p_label, is_primary=True),
                Widget(f"{prefix}4", "button", s_label),
            )
        else:
            self._widgets = (
                Widget(f"{prefix}7", "button", s_label),
                Widget(f"{prefix}3", "button", p_label, is_primary=True),
                Widget(f"{prefix}9", "checkbox", c_label),
                Widget(f"{prefix}5", "textfield", t_label),
            )
        self.require_check = require_check_for_submit
        self.reset("submit_form")

    # -- environment interface -------------------------------------------
    def reset(self, goal_name):
        self.goal_name = goal_name
        self.goal = dict(GOALS[goal_name])
        self.state = {
            "has_text": False,
            "checked": False,
            "dialog_open": False,
            "submitted": False,
        }
        self.steps = 0
        return self.observe()

    def observe(self):
        return Observation(self.app, self._widgets, dict(self.state))

    def goal_reached(self):
        return all(self.state.get(k) == v for k, v in self.goal.items())

    def step(self, action):
        """Returns (obs, delta, reward, done, info)."""
        self.steps += 1
        before = dict(self.state)
        error = None
        reward = -0.05
        w = self._widget(action.wid)

        if w is None or not w.enabled:
            error = "unknown_or_disabled_widget"
        elif action.verb == "type":
            if w.wtype == "textfield" and not self.state["dialog_open"]:
                self.state["has_text"] = True
            elif self.state["dialog_open"]:
                error = "dialog_open_blocks_typing"
        elif action.verb == "click":
            if w.wtype == "checkbox" and not self.state["dialog_open"]:
                self.state["checked"] = not self.state["checked"]
            elif w.wtype == "button" and w.is_primary:
                if self.state["dialog_open"]:
                    self.state["dialog_open"] = False
                elif not self.state["has_text"]:
                    error = "validation_empty"
                elif self.require_check and not self.state["checked"]:
                    error = "validation_unchecked"
                elif self.goal_name == "agree_and_submit" and not self.state["checked"]:
                    error = "validation_unchecked"
                else:
                    self.state["submitted"] = True
            elif w.wtype == "button":  # secondary
                if self.state["dialog_open"]:
                    self.state["dialog_open"] = False
                else:
                    self.state["dialog_open"] = True
            else:
                error = "click_on_textfield_no_effect"

        if error:
            reward = -0.3
        delta = tuple(sorted(
            (k, v) for k, v in self.state.items() if before.get(k) != v
        ))
        outcome = (("error", error),) + delta if error else delta
        if not outcome:
            outcome = (("no_change", True),)

        done = self.goal_reached()
        if done:
            reward = 1.0
        info = {"error": error, "goal": self.goal_name}
        return self.observe(), outcome, reward, done, info

    def _widget(self, wid):
        for w in self._widgets:
            if w.wid == wid:
                return w
        return None
