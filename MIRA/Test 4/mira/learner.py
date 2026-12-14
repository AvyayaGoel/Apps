"""Mira's learning core (spec section 5) - Test 4 changes vs Tests 1-3.

Three things Tests 1-3 did NOT do, done here:

1. **It learns which clues matter.** Tests 1-2 hard-coded "ignore colour";
   Test 3 hard-coded the abstract context. Here the context features are
   *selected from experience* by greedy conditional information gain over
   recorded transitions. A feature (widget colour, app name, widget label)
   is kept only if it improves outcome prediction *given the features
   already kept*. Redundant clues (the label, once widget type + is-primary
   are known) drop out on their own - nothing about colour or labels is
   hand-coded.

2. **Outcomes are probabilistic, with recency weighting.** Every
   (context, action) keeps weighted counts over outcome signatures, so a
   stochastic action (15% transient failure) is learned as "usually works",
   not as a deterministic rule from one fluke (spec 16, Test 1 next-step 3).
   Old evidence decays (weight 0.995 per transition) so changed rules can
   be re-learned instead of being outvoted forever.

3. **Delayed effects are attributed.** If an action's real effect shows up
   two steps later (a "save" that completes asynchronously), the learner
   records a *delayed* transition from the originating action, so the
   planner can decide to act now and wait, instead of re-clicking.

Baselines kept for honest comparison (spec 5.2, 18):
``mode="exact"``  - condition on *all* features (memorisation; cannot
                    transfer when labels/colours change).
``mode="none"``   - condition on the action only (no learning of context).

The model is just the recorded transition samples (capped FIFO), persisted
as JSON. Counters are rebuilt from samples; that is what makes recency
weighting and context re-selection after new experience straightforward.
"""

from __future__ import annotations

import json
import math
import os
from collections import Counter, defaultdict

MAX_SAMPLES = 8000
DECAY = 0.995  # per-transition recency weight
GAIN_THRESHOLD = 0.05  # nats of conditional information gain to keep a feature
RESELECT_EVERY = 300  # transitions between feature re-selections (speed)
MAX_FEATURES = 10


def _entropy(counter):
    total = sum(counter.values())
    if total <= 0:
        return 0.0
    h = 0.0
    for c in counter.values():
        p = c / total
        h -= p * math.log(p)
    return h


def _cond_entropy(samples, keys):
    """H(outcome | keys...) estimated from samples (unweighted)."""
    groups = defaultdict(Counter)
    for s in samples:
        groups[tuple(s["features"].get(k) for k in keys)][s["outcome"]] += 1
    total = len(samples)
    if not total:
        return 0.0
    return sum((sum(c.values()) / total) * _entropy(c)
               for c in groups.values())


class Learner:
    def __init__(self, mode="learned"):
        assert mode in ("learned", "exact", "none")
        self.mode = mode
        self.samples = []  # dicts: idx, features, action, outcome, reward
        self.delayed = []  # dicts: features, action, delta(dict), lag
        self.transitions_seen = 0
        self._selected = None  # cached feature selection
        self._selected_at = -10 ** 9
        self._built_at = -1  # transitions_seen when counters were built
        self._counters = {}  # level -> {(action, ctx): Counter(outcome)}
        self._rewards = {}  # level -> {(action, ctx): [tot, pos]}
        self._delayed_counters = defaultdict(Counter)
        self.delayed_lag = None
        self._outcome_deltas = {}  # outcome sig -> delta dict (latest seen)

    # -- recording ---------------------------------------------------------
    @staticmethod
    def _norm_features(features):
        out = {}
        for k, v in features.items():
            if isinstance(v, bool):
                out[k] = "T" if v else "F"
            elif v is None:
                out[k] = "?"
            else:
                out[k] = str(v)
        return out

    def record(self, features, action, outcome, delta, reward):
        self.transitions_seen += 1
        self.samples.append({
            "idx": self.transitions_seen,
            "features": self._norm_features(features),
            "action": action,
            "outcome": outcome,
            "reward": float(reward),
        })
        if len(self.samples) > MAX_SAMPLES:
            self.samples = self.samples[-MAX_SAMPLES:]
        if delta:
            self._outcome_deltas[outcome] = dict(delta)

    def record_delayed(self, features, action, delta, lag):
        """Attribute an effect observed `lag` steps later to its origin."""
        self.delayed.append({
            "features": self._norm_features(features),
            "action": action,
            "delta": {k: ("T" if v is True else "F" if v is False else str(v))
                      for k, v in delta.items()},
            "lag": int(lag),
        })
        if len(self.delayed) > 2000:
            self.delayed = self.delayed[-2000:]
        self._built_at = -1  # force rebuild of delayed counters

    # -- feature selection (learned mode) ----------------------------------
    def candidate_features(self):
        names = set()
        for s in self.samples:
            names.update(s["features"].keys())
        # A feature seen with a value per sample row beyond this is an ID,
        # not a clue; it cannot generalise and is excluded up front.
        keep = []
        for name in sorted(names):
            distinct = {s["features"].get(name) for s in self.samples}
            if 1 < len(distinct) <= 64:
                keep.append(name)
        return keep

    def select_features(self, force=False):
        """Greedy forward selection by conditional information gain."""
        if self.mode == "exact":
            return self.candidate_features()
        if self.mode == "none":
            return []
        if self._selected is not None and not force:
            return list(self._selected)
        if not self.samples:
            self._selected = []
            return []
        selected = []
        # Action is always conditioned on: gains are *within* an action kind.
        base_keys = ["__action__"]
        for s in self.samples:
            s["features"]["__action__"] = s["action"]
        current = _cond_entropy(self.samples, base_keys)
        remaining = [f for f in self.candidate_features() if f != "__action__"]
        while remaining and len(selected) < MAX_FEATURES:
            best, best_gain = None, GAIN_THRESHOLD
            for f in remaining:
                gain = current - _cond_entropy(self.samples,
                                               base_keys + selected + [f])
                if gain > best_gain:
                    best, best_gain = f, gain
            if best is None:
                break
            selected.append(best)
            remaining.remove(best)
            current -= best_gain
        # Held-out pruning: a feature kept on finite samples can be a fluke
        # (e.g. colour, randomised per episode, appears to "explain" the
        # 15% flake failures in-sample). Keep only features whose gain
        # given the others also shows up on odd-indexed samples it was
        # not selected on. Genuine clues survive; flukes do not.
        if len(self.samples) >= 40 and selected:
            held = [s for s in self.samples if s["idx"] % 2 == 1]
            if len(held) >= 20:
                full_h = _cond_entropy(held, base_keys + selected)
                kept = []
                for f in selected:
                    others = [x for x in selected if x != f]
                    gain_h = _cond_entropy(held, base_keys + others) - full_h
                    if gain_h > 0.02:
                        kept.append(f)
                selected = kept
        for s in self.samples:
            s["features"].pop("__action__", None)
        self._selected = selected
        return list(selected)

    def feature_report(self):
        """Per-feature gain given the action only - for the experiment table."""
        if not self.samples:
            return {}
        for s in self.samples:
            s["features"]["__action__"] = s["action"]
        base = _cond_entropy(self.samples, ["__action__"])
        report = {}
        for f in self.candidate_features():
            if f == "__action__":
                continue
            report[f] = round(base - _cond_entropy(
                self.samples, ["__action__", f]), 4)
        for s in self.samples:
            s["features"].pop("__action__", None)
        return report

    # -- counters ------------------------------------------------------------
    def _levels(self):
        if self.mode == "exact":
            return ["full"]
        if self.mode == "none":
            return ["action"]
        return ["selected", "action"]

    def _rebuild(self):
        if self.mode == "learned" and (
                self._selected is None
                or (not self._selected and len(self.samples) >= 40)
                or self.transitions_seen - self._selected_at >= RESELECT_EVERY):
            self.select_features(force=True)
            self._selected_at = self.transitions_seen
        self._counters = {lvl: defaultdict(Counter) for lvl in self._levels()}
        self._rewards = {lvl: defaultdict(lambda: [0.0, 0.0])
                         for lvl in self._levels()}
        now = self.transitions_seen
        for s in self.samples:
            w = DECAY ** max(0, now - s["idx"])
            feats = s["features"]
            ctxs = {}
            if "full" in self._counters:
                ctxs["full"] = tuple(sorted(feats.items()))
            if "selected" in self._counters:
                ctxs["selected"] = tuple((k, feats.get(k))
                                         for k in self._selected)
            if "action" in self._counters:
                ctxs["action"] = ()
            for lvl, ctx in ctxs.items():
                key = (s["action"], ctx)
                self._counters[lvl][key][s["outcome"]] += w
                st = self._rewards[lvl][key]
                st[0] += w
                if s["reward"] > 0.5:
                    st[1] += w
        self._delayed_counters = defaultdict(Counter)
        self.delayed_lag = None
        lags = Counter()
        for d in self.delayed:
            ctx = self._ctx_of(d["features"])
            delta_sig = tuple(sorted(d["delta"].items()))
            self._delayed_counters[(d["action"], ctx)][delta_sig] += 1
            self._delayed_counters[(d["action"], ())][delta_sig] += 1
            lags[d["lag"]] += 1
        if lags:
            self.delayed_lag = lags.most_common(1)[0][0]
        self._built_at = self.transitions_seen

    def _ctx_of(self, feats, fallback_full=False):
        if self.mode == "exact":
            return tuple(sorted(feats.items()))
        if self.mode == "none":
            return ()
        sel = self._selected if self._selected is not None else self.select_features()
        return tuple((k, feats.get(k)) for k in sel)

    def _ensure_built(self):
        if self._built_at < 0 or self.transitions_seen - self._built_at >= 25:
            self._rebuild()

    # -- prediction ----------------------------------------------------------
    def predict(self, features, action):
        """(outcome_sig, delta, confidence, support, level) or Nones.

        Planner must only traverse transitions with support >= 2 weighted
        observations - Test 3 showed BFS otherwise exploits phantom
        backoff predictions and loops.
        """
        self._ensure_built()
        feats = self._norm_features(features)
        for lvl in self._levels():
            ctx = self._ctx_of(feats)
            if lvl == "action":
                ctx = ()
            counter = self._counters[lvl].get((action, ctx))
            if counter:
                total = sum(counter.values())
                best, cnt = counter.most_common(1)[0]
                return (best, dict(self._outcome_deltas.get(best, {})),
                        cnt / total, total, lvl)
        return None, {}, 0.0, 0.0, None

    def success_prob(self, features, action):
        self._ensure_built()
        feats = self._norm_features(features)
        for lvl in self._levels():
            ctx = self._ctx_of(feats)
            if lvl == "action":
                ctx = ()
            st = self._rewards[lvl].get((action, ctx))
            if st and st[0] >= 2:
                return st[1] / st[0]
        return None

    def predict_delayed(self, features, action):
        """(delta_dict, confidence, support) for the delayed effect, or Nones."""
        self._ensure_built()
        feats = self._norm_features(features)
        ctx = self._ctx_of(feats)
        counter = self._delayed_counters.get((action, ctx))
        if not counter:
            counter = self._delayed_counters.get((action, ()))
        if not counter:
            return None, 0.0, 0.0
        total = sum(counter.values())
        best, cnt = counter.most_common(1)[0]
        delta = {}
        for k, v in best:
            delta[k] = True if v == "T" else False if v == "F" else v
        return delta, cnt / total, float(total)

    def tried_count(self, features, action):
        """Raw (unweighted) times this action was tried in this context -
        used by the explorer. From counters of the finest level."""
        self._ensure_built()
        lvl = self._levels()[0]
        ctx = self._ctx_of(self._norm_features(features))
        if lvl == "action":
            ctx = ()
        c = self._counters[lvl].get((action, ctx))
        return sum(c.values()) if c else 0.0

    # -- persistence ---------------------------------------------------------
    def save(self, path):
        self._ensure_built()
        data = {
            "mode": self.mode,
            "transitions_seen": self.transitions_seen,
            "selected": self._selected,
            "samples": self.samples[-MAX_SAMPLES:],
            "delayed": self.delayed,
            "outcome_deltas": self._outcome_deltas,
        }
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)  # atomic: a crash never leaves a torn model

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        learner = cls(mode=data.get("mode", "learned"))
        learner.transitions_seen = data.get("transitions_seen", 0)
        learner.samples = data.get("samples", [])
        learner.delayed = data.get("delayed", [])
        learner._outcome_deltas = data.get("outcome_deltas", {})
        learner._selected = data.get("selected")
        learner._selected_at = learner.transitions_seen
        learner._built_at = -1
        return learner

    def stats(self):
        self._ensure_built()
        return {
            "mode": self.mode,
            "transitions_seen": self.transitions_seen,
            "samples_kept": len(self.samples),
            "selected_features": list(self._selected or []),
            "delayed_samples": len(self.delayed),
            "delayed_lag": self.delayed_lag,
        }
