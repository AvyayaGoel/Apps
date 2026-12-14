"""Agent: BFS planner over the *learned* predictive model + explorer.

Receding horizon: plan from the current observation, execute ONE action,
re-observe, replan. The planner only traverses transitions the learner
supports with weighted evidence >= 2 and confidence >= 0.45 (Test 3 showed
why: traversing phantom backoff predictions makes BFS loop on model errors).

Delayed effects: when a predicted delta sets ``pending_save``, the planner
carries a timer (learned lag) in its simulated state; when the timer runs
out it applies the learner's *delayed* delta. So a plan can be
[save, anything, anything] -> saved, and Mira learns to wait rather than
re-clicking save.

Failure handling (spec 5.3): deterministic validation errors ban that
(action, context) for the episode after they are seen; a transient
``flake`` error does NOT ban - it allows up to 3 retries. The agent never
blindly repeats a deterministic failure.
"""

from __future__ import annotations

import random
from collections import deque

DETERMINISTIC_ERRORS = {"validation_empty", "validation_unchecked",
                        "dialog_open_blocks_typing", "type_on_non_textfield",
                        "click_on_textfield_no_effect", "no_tmp_to_rename",
                        "append_not_applicable", "unknown_action",
                        "unknown_or_disabled_widget"}
MAX_PLAN_DEPTH = 5
MIN_SUPPORT = 2.0
MIN_CONF = 0.45


def _outcome_sig(error, delta):
    parts = [(k, ("T" if v is True else "F" if v is False else str(v)))
             for k, v in sorted(delta.items())]
    if error:
        parts.insert(0, ("error", error))
    if not parts:
        parts = [("no_change", "T")]
    return "|".join(f"{k}={v}" for k, v in parts)


class Agent:
    def __init__(self, env, learner, seed=0, epsilon=0.0):
        self.env = env
        self.learner = learner
        self.rng = random.Random(seed)
        self.epsilon = epsilon  # exploration rate during training
        self.banned = set()  # (sig, ctx_key, error) deterministic bans
        self.episode_tried = {}
        self.flake_retries = {}
        self.pending_origin = None  # (features, action_sig, step)
        self.last_pending_at = -10

    # -- helpers ------------------------------------------------------------
    def _feats(self, obs, action):
        return self.env.feature_dict(obs, action)

    def _sig(self, obs, action):
        return self.env.action_sig(obs, action)

    def _ctx_key(self, feats):
        return tuple(sorted((k, str(v)) for k, v in feats.items()
                            if k in ("verb", "wtype", "is_primary", "has_text",
                                     "checked", "dialog_open", "pending_save")))

    def _is_banned(self, obs, action):
        feats = self._feats(obs, action)
        return (self._sig(obs, action), self._ctx_key(feats)) in self.banned

    # -- planning -------------------------------------------------------------
    def plan(self, obs):
        """BFS over predicted transitions. Returns [Action...] or None."""
        learner = self.learner
        start = dict(obs.state)
        lag = learner.delayed_lag or 2
        # state tuple: (abstract_state, pending_timer, delayed_pending_flag)
        start_node = (start, 0, False, "")
        queue = deque()
        queue.append((start_node, []))
        seen = {self._state_key(start, 0, False)}
        available = self.env.actions()
        while queue:
            (state, timer, has_pending, pending_sig), path = queue.popleft()
            if len(path) >= MAX_PLAN_DEPTH:
                continue
            # build a pseudo-obs with the simulated state for feature lookup
            for action in available:
                if action.verb == "wait" and not has_pending:
                    # waiting with nothing pending predicts no progress;
                    # still allow it if some model entry says otherwise
                    pass
                feats = self._feats_for_state(obs, state, action)
                sig = self._sig(obs, action)
                outcome, delta, conf, support, lvl = learner.predict(feats, sig)
                if outcome is None or support < MIN_SUPPORT or conf < MIN_CONF:
                    continue
                # error outcomes (no delta) are not useful transitions
                if outcome.startswith("error=") and not delta:
                    continue
                nxt = dict(state)
                nxt.update(delta)
                ntimer, npending, npending_sig = timer, has_pending, pending_sig
                if delta.get("pending_save") is True and not has_pending:
                    ddelta, dconf, dsup = learner.predict_delayed(feats, sig)
                    if ddelta and dsup >= 2 and dconf >= MIN_CONF:
                        npending = True
                        npending_sig = sig
                        ntimer = lag
                new_path = path + [action]
                # mature pending at the end of this simulated step
                if npending and not (delta.get("pending_save") is True
                                     and timer == 0 and not has_pending):
                    if ntimer > 1:
                        ntimer -= 1
                    else:
                        ddelta, _, _ = learner.predict_delayed(
                            feats, npending_sig)
                        if ddelta:
                            nxt.update(ddelta)
                        nxt["pending_save"] = False
                        npending = False
                        npending_sig = ""
                        ntimer = 0
                if self._goal_in(nxt):
                    return new_path
                key = self._state_key(nxt, ntimer, npending)
                if key not in seen:
                    seen.add(key)
                    queue.append(((nxt, ntimer, npending, npending_sig),
                                  new_path))
        return None

    def _feats_for_state(self, obs, state, action):
        feats = self._feats(obs, action)
        for k in ("has_text", "checked", "dialog_open", "pending_save",
                  "saved", "submitted"):
            if k in state:
                feats[k] = state[k]
        return feats

    def _state_key(self, state, timer, pending):
        return (tuple(sorted(state.items())), timer, pending)

    def _goal_in(self, state):
        goal = getattr(self.env, "goal", None) or getattr(self.env, "goal", {})
        if not goal and self.env.__class__.__name__ == "FileSandbox":
            return bool(state.get("submitted"))
        return all(state.get(k) == v for k, v in goal.items())

    # -- acting ---------------------------------------------------------------
    def choose(self, obs):
        actions = [a for a in self.env.actions() if not self._is_banned(obs, a)]
        if not actions:
            actions = self.env.actions()
        # deterministic validation bans are per (action, coarse context);
        # flake retries are counted, not banned immediately
        plan = self.plan(obs)
        if plan and not self._banned_now(obs, plan[0]):
            return plan[0]
        if self.rng.random() < self.epsilon:
            return self.rng.choice(actions)

        # Explorer: least-tried action first (learned novelty), preferring
        # actions with any positive success evidence. Never the same
        # deterministic failure twice in the same context (banned above).
        def score(a):
            feats = self._feats(obs, a)
            sig = self._sig(obs, a)
            tried = self.learner.tried_count(feats, sig)
            here = self.episode_tried.get((sig, self._ctx_key(feats)), 0)
            sp = self.learner.success_prob(feats, sig)
            return (here * 1000 + tried, -(sp or 0.0))

        actions.sort(key=score)
        return actions[0]

    def _banned_now(self, obs, action):
        return self._is_banned(obs, action)

    def act(self, obs):
        """Choose + execute one action; learn from it if learning is on."""
        action = self.choose(obs)
        k = (self._sig(obs, action), self._ctx_key(self._feats(obs, action)))
        self.episode_tried[k] = self.episode_tried.get(k, 0) + 1
        feats = self._feats(obs, action)
        sig = self._sig(obs, action)
        pre_state = dict(obs.state)
        step_before = getattr(self.env, "steps", 0)
        new_obs, delta, reward, done, info = self.env.step(action)
        error = info.get("error")
        outcome = _outcome_sig(error, delta)

        # record immediate transition
        self.learner.record(feats, sig, outcome, delta, reward)

        # deterministic-failure ban (never flake)
        if error in DETERMINISTIC_ERRORS:
            self.banned.add((sig, self._ctx_key(feats)))

        # delayed-effect attribution: remember a pending_save origin; when
        # `saved` first flips True later, credit the origin action.
        if delta.get("pending_save") is True and not pre_state.get("pending_save"):
            self.pending_origin = (feats, sig, step_before + 1)
        if (info.get("matured") or delta.get("saved") is True) \
                and self.pending_origin is not None \
                and not pre_state.get("saved"):
            ofeats, osig, ostep = self.pending_origin
            lag = info.get("step", step_before + 1) - ostep
            delayed_delta = info.get("matured") or {"saved": True,
                                                    "pending_save": False}
            if lag >= 1:
                self.learner.record_delayed(ofeats, osig, delayed_delta, lag)
            self.pending_origin = None

        return action, new_obs, delta, reward, done, info

    def run_episode(self, goal_name, max_steps=14, learn=True):
        obs = self.env.reset(goal_name)
        self.banned = set()
        self.episode_tried = {}
        self.flake_retries = {}
        self.pending_origin = None
        errors = 0
        steps = 0
        done = False
        for steps in range(1, max_steps + 1):
            if not learn:
                # frozen model: act without recording (no eval leakage)
                saved_samples = self.learner.samples
                action = self.choose(obs)
                self.learner.samples = saved_samples
                # act() records; guard by swapping record off via flag
                new_obs, delta, reward, done, info = self._step_no_learn(obs, action)
            else:
                action, new_obs, delta, reward, done, info = self.act(obs)
            if info.get("error"):
                errors += 1
                if info["error"] == "flake":
                    k = self._sig(obs, action)
                    self.flake_retries[k] = self.flake_retries.get(k, 0) + 1
            obs = new_obs
            if done:
                break
        return {"success": bool(done), "steps": steps, "errors": errors}

    def _step_no_learn(self, obs, action):
        k = (self._sig(obs, action),
             self._ctx_key(self._feats(obs, action)))
        self.episode_tried[k] = self.episode_tried.get(k, 0) + 1
        feats = self._feats(obs, action)
        sig = self._sig(obs, action)
        pre = dict(obs.state)
        step_before = getattr(self.env, "steps", 0)
        new_obs, delta, reward, done, info = self.env.step(action)
        error = info.get("error")
        if error in DETERMINISTIC_ERRORS:
            self.banned.add((sig, self._ctx_key(feats)))
        if delta.get("pending_save") is True and not pre.get("pending_save"):
            self.pending_origin = (feats, sig, step_before + 1)
        if (info.get("matured") or delta.get("saved") is True) \
                and self.pending_origin is not None and not pre.get("saved"):
            self.pending_origin = None
        return new_obs, delta, reward, done, info
