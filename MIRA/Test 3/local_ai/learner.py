"""The learning core (spec section 5).

This is deliberately *not* a stored script and *not* an LLM. It is a
predictive model of action consequences:

    (context, action)  ->  predicted outcome delta, and P(reward > 0)

learned from experienced transitions, with a hierarchical context:

  L0 exact     (app, label, verb, widget-type, is-primary, enabled,
                has_text, dialog_open, checked)
  L1 abstract  (verb, widget-type, is-primary, enabled,
                has_text, dialog_open, checked)          <- drops app/label
  L2 coarse    (verb, widget-type, enabled)

Prediction backs off L1 -> L2. Because L1/L2 contain no app name or widget
label, knowledge learned in one application transfers to an unfamiliar one
with different labels - which is exactly what an L0-only ("memorisation")
model cannot do. `mode="exact"` exists purely as that baseline, so the
experiments can measure the difference instead of asserting it (spec 5.2).

The model is persisted to disk as JSON counts and can be reloaded after a
restart (Experiment B).
"""

from __future__ import annotations

import json
import os
from collections import Counter, defaultdict

STATE_KEYS = ("has_text", "checked", "dialog_open", "submitted")


def action_signature(obs, action):
    """Abstract identity of an action: what kind of control, not which label."""
    w = obs.widget(action.wid)
    if w is None:
        return (action.verb, "unknown", False, False)
    return (action.verb, w.wtype, bool(w.is_primary), bool(w.enabled))


def context_keys(state, sig, app=None, label=None):
    verb, wtype, is_primary, enabled = sig
    l0 = (app, label, verb, wtype, is_primary, enabled,
          state.get("has_text"), state.get("dialog_open"), state.get("checked"))
    l1 = (verb, wtype, is_primary, enabled,
          state.get("has_text"), state.get("dialog_open"), state.get("checked"))
    # L2 keeps is_primary: dropping it would merge primary and secondary
    # buttons, whose consequences are opposite (observed model exploitation).
    l2 = (verb, wtype, is_primary, enabled)
    return {0: l0, 1: l1, 2: l2}


def _enc_val(v):
    if isinstance(v, bool):
        return {"b": v}
    return {"s": str(v)}


def _dec_val(d):
    if "b" in d:
        return bool(d["b"])
    return d.get("s", "")


def _enc_key(key):
    return [_enc_val(v) if v is not None else {"s": None} for v in key]


def _dec_key(lst):
    out = []
    for d in lst:
        if d.get("s", "") is None and "b" not in d:
            out.append(None)
        else:
            out.append(_dec_val(d))
    return tuple(out)


def _enc_outcome(outcome):
    return [[k, _enc_val(v)] for k, v in outcome]


def _dec_outcome(lst):
    return tuple((k, _dec_val(v)) for k, v in lst)


class Learner:
    def __init__(self, mode="abstract"):
        assert mode in ("abstract", "exact")
        self.mode = mode
        # level -> context_key -> Counter(outcome -> count)
        self.outcomes = {0: defaultdict(Counter), 1: defaultdict(Counter),
                         2: defaultdict(Counter)}
        # level -> context_key -> [total, positives]
        self.reward_stats = {0: defaultdict(lambda: [0, 0]),
                             1: defaultdict(lambda: [0, 0]),
                             2: defaultdict(lambda: [0, 0])}
        self.transitions_seen = 0

    # -- recording -------------------------------------------------------
    def record(self, obs, action, outcome, reward):
        w = obs.widget(action.wid)
        sig = action_signature(obs, action)
        keys = context_keys(obs.state, sig, obs.app, w.label if w else None)
        for level, key in keys.items():
            # Recency decay: old evidence fades so changed rules can be
            # re-learned instead of being outvoted forever by stale counts
            # (spec 6.2: update outdated beliefs). Equilibrium count ~50.
            counter = self.outcomes[level][key]
            for k in list(counter):
                counter[k] *= 0.98
            counter[outcome] += 1
            st = self.reward_stats[level][key]
            st[0] = st[0] * 0.98 + 1
            if reward > 0.5:
                st[1] = st[1] * 0.98 + 1
        self.transitions_seen += 1

    # -- prediction ------------------------------------------------------
    def _levels_bias(self):
        return [0] if self.mode == "exact" else [1, 2]

    def predict_outcome(self, state, sig, app=None, label=None):
        """(outcome, confidence, support, level) or (None, 0, 0, -1).

        Level/support are reported so the planner can refuse to traverse
        phantom transitions backed only by coarse backoff - otherwise BFS
        exploits model errors and loops (observed in testing).
        """
        keys = context_keys(state, sig, app, label)
        combined = Counter()
        if self.mode == "exact":
            combined.update(self.outcomes[0].get(keys[0], {}))
            level = 0
        else:
            l1 = self.outcomes[1].get(keys[1], {})
            l2 = self.outcomes[2].get(keys[2], {})
            l1_total = sum(l1.values())
            if l1_total >= 2:
                combined.update(l1)
                level = 1
            elif l1:
                for k, c in l1.items():
                    combined[k] += 2 * c
                for k, c in l2.items():
                    combined[k] += c
                level = 2  # blended backoff: advisory only, planner must not traverse
            else:
                combined.update(l2)
                level = 2
        if not combined:
            return None, 0.0, 0.0, -1
        best, count = combined.most_common(1)[0]
        conf = count / sum(combined.values())
        src = self.outcomes[level].get(keys[level], {}) if level >= 0 else {}
        support = float(sum(src.values())) if self.mode == "exact" or level == 1 \
            else float(sum(combined.values()))
        return best, conf, support, level

    def success_prob(self, state, sig, app=None, label=None):
        keys = context_keys(state, sig, app, label)
        levels = self._levels_bias()
        for level in levels:
            tot, pos = self.reward_stats[level].get(keys[level], [0, 0])
            if tot >= 3:
                return pos / tot
        # back off to any level with data
        for level in levels:
            tot, pos = self.reward_stats[level].get(keys[level], [0, 0])
            if tot:
                return pos / tot
        return None

    def known_count(self, state, sig, app=None, label=None):
        keys = context_keys(state, sig, app, label)
        level = 0 if self.mode == "exact" else 1
        return sum(self.outcomes[level].get(keys[level], {}).values())

    def apply_outcome(self, state, outcome):
        """Predicted next abstract state after `outcome`."""
        nxt = dict(state)
        for k, v in outcome or ():
            if k in STATE_KEYS:
                nxt[k] = v
        return nxt

    # -- persistence -----------------------------------------------------
    def save(self, path):
        data = {"mode": self.mode, "transitions_seen": self.transitions_seen,
                "outcomes": {}, "rewards": {}}
        for level in (0, 1, 2):
            lvl = {}
            for key, counter in self.outcomes[level].items():
                lvl[json.dumps(_enc_key(key))] = {
                    json.dumps(_enc_outcome(o)): c for o, c in counter.items()
                }
            data["outcomes"][str(level)] = lvl
            rew = {}
            for key, st in self.reward_stats[level].items():
                rew[json.dumps(_enc_key(key))] = st
            data["rewards"][str(level)] = rew
        tmp = path + ".tmp"
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)  # atomic: a crash never leaves a torn model

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        learner = cls(mode=data.get("mode", "abstract"))
        learner.transitions_seen = data.get("transitions_seen", 0)
        for level in (0, 1, 2):
            for k_json, counter in data["outcomes"].get(str(level), {}).items():
                key = _dec_key(json.loads(k_json))
                for o_json, c in counter.items():
                    learner.outcomes[level][key][_dec_outcome(json.loads(o_json))] = c
            for k_json, st in data["rewards"].get(str(level), {}).items():
                learner.reward_stats[level][_dec_key(json.loads(k_json))] = list(st)
        return learner

    def stats(self):
        return {
            "mode": self.mode,
            "transitions_seen": self.transitions_seen,
            "abstract_contexts": len(self.outcomes[1]),
            "exact_contexts": len(self.outcomes[0]),
        }
