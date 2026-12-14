"""Model-based planner + episode runner (spec sections 5.1, 5.3).

Planning is a short breadth-first search over the learner's *predicted*
abstract transitions. If reality disagrees with the prediction the
transition is recorded, the failed (state, action) pair is banned for the
rest of the episode, and the planner tries something else - it never just
repeats a failed action (spec 5.3).
"""

from __future__ import annotations

import random
from collections import deque

from .learner import action_signature


def _abstract_actions(obs):
    """Map abstract action signature -> a concrete Action in this obs."""
    mapping = {}
    for a in obs.actions():
        sig = action_signature(obs, a)
        mapping.setdefault(sig, a)
    return mapping


def _goal_satisfied(state, goal):
    return all(state.get(k) == v for k, v in goal.items())


def plan_first_action(obs, goal, learner, banned=frozenset(), max_depth=4):
    """BFS over predicted transitions. Returns a concrete Action or None."""
    mapping = _abstract_actions(obs)
    start = tuple(sorted(obs.state.items()))
    start_state = dict(obs.state)
    queue = deque()
    queue.append((start_state, []))
    visited = {start}
    while queue:
        state, path = queue.popleft()
        if len(path) >= max_depth:
            continue
        for sig, concrete in mapping.items():
            state_key = tuple(sorted(state.items()))
            if (sig, state_key) in banned:
                continue
            w = obs.widget(concrete.wid)
            outcome, conf, support, _lvl = learner.predict_outcome(
                state, sig, obs.app, w.label if w else None)
            # Only traverse specific, supported transitions. Coarse-backoff
            # (L2) guesses create phantom paths the planner then loops on:
            # L2 ignores dialog state, so it "believes" typing works while a
            # dialog is open. L2 remains useful for novelty ranking only.
            if outcome is None or conf < 0.5 or support < 1.5 or _lvl > 1:
                continue
            nxt = learner.apply_outcome(state, outcome)
            npath = path + [concrete]
            if _goal_satisfied(nxt, goal):
                return npath[0]
            key = tuple(sorted(nxt.items()))
            if key not in visited and nxt != state:
                visited.add(key)
                queue.append((nxt, npath))
    return None


def choose_action(obs, goal, learner, banned, rng, epsilon=0.0):
    mapping = _abstract_actions(obs)
    state_key = tuple(sorted(obs.state.items()))
    available = [a for sig, a in mapping.items()
                 if (sig, state_key) not in banned]
    if not available:
        available = list(mapping.values())
    if learner is None or rng.random() < epsilon:
        return rng.choice(available)
    planned = plan_first_action(obs, goal, learner, banned)
    if planned is not None:
        sig = action_signature(obs, planned)
        if (sig, state_key) not in banned:
            return planned

    # No known path: explore the least-known abstract action (novelty).
    def novelty(action):
        w = obs.widget(action.wid)
        return learner.known_count(obs.state, action_signature(obs, action),
                                   obs.app, w.label if w else None)

    available.sort(key=novelty)
    least = novelty(available[0])
    pool = [a for a in available if novelty(a) == least]
    return rng.choice(pool)


def run_episode(env, goal_name, learner=None, epsilon=0.0, rng=None,
                max_steps=8, record=True):
    """Run one episode. Returns (success, steps, errors)."""
    rng = rng or random.Random()
    obs = env.reset(goal_name)
    goal = env.goal
    banned = set()
    errors = 0
    for step in range(1, max_steps + 1):
        action = choose_action(obs, goal, learner, banned, rng, epsilon)
        sig = action_signature(obs, action)
        state_key = tuple(sorted(obs.state.items()))
        next_obs, outcome, reward, done, info = env.step(action)
        if learner is not None and record:
            learner.record(obs, action, outcome, reward)
        if info.get("error"):
            errors += 1
            banned.add((sig, state_key))  # try something else, don't repeat
        obs = next_obs
        if done:
            return True, step, errors
    return False, max_steps, errors
