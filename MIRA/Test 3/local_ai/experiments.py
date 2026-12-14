"""Reproducible experiments A-E from spec section 18.

Run:  python -m local_ai.experiments [--episodes N] [--seed S] [--eval N]

 A  capability before vs after experience
 B  retention after save -> restart -> load
 C  transfer: train in app A, test in renamed app B,
    vs exact-memorisation baseline and vs a random (non-learning) baseline
 D  failure recovery: episodes that succeed despite an early error
 E  resource use: current RSS + idle sample (target: idle core < 100 MB)
"""

from __future__ import annotations

import argparse
import os
import random
import tempfile

from .environments import SimulatedApp
from .learner import Learner
from .planner import run_episode
from .resource_monitor import measure_idle_mb, rss_mb

TASKS = ["submit_form", "open_settings", "agree_and_submit"]


def train(env, learner, episodes, seed=0, task_cycle=TASKS):
    rng = random.Random(seed)
    results = []
    for i in range(episodes):
        eps = max(0.05, 0.45 * (1 - i / max(1, episodes)))
        ok, steps, errs = run_episode(env, task_cycle[i % len(task_cycle)],
                                      learner, epsilon=eps, rng=rng)
        results.append((ok, steps, errs))
    return results


def evaluate(env_factory, learner, n=30, seed=99, tasks=("submit_form",)):
    rng = random.Random(seed)
    env = env_factory()
    ok_count, total_steps, total_errors, recovered = 0, 0, 0, 0
    for i in range(n):
        # record=False: held-out evaluation must not learn (no test leakage)
        ok, steps, errs = run_episode(env, tasks[i % len(tasks)], learner,
                                      epsilon=0.0, rng=rng, record=False)
        ok_count += bool(ok)
        total_steps += steps
        total_errors += errs
        if ok and errs > 0:
            recovered += 1
    return {"n": n, "success_rate": ok_count / n if n else 0.0,
            "avg_steps": total_steps / n if n else 0,
            "errors": total_errors, "recovered_after_failure": recovered}


def run_all(train_episodes=150, eval_n=30, seed=7):
    out = {}
    env_a = lambda: SimulatedApp("A")  # noqa: E731
    env_b = lambda: SimulatedApp("B")  # noqa: E731

    learner = Learner(mode="abstract")
    out["before_in_A"] = evaluate(env_a, learner, eval_n, seed)
    out["before_in_B_randomlike"] = evaluate(env_b, learner, eval_n, seed)

    train(env_a(), learner, train_episodes, seed)
    out["learner_stats"] = learner.stats()
    out["after_in_A"] = evaluate(env_a, learner, eval_n, seed)
    out["after_in_B_transfer"] = evaluate(env_b, learner, eval_n, seed)
    out["recovery_in_B"] = out["after_in_B_transfer"]["recovered_after_failure"]

    # Experiment C baselines -------------------------------------------------
    exact = Learner(mode="exact")
    train(env_a(), exact, train_episodes, seed)
    out["exact_memoriser_in_B"] = evaluate(env_b, exact, eval_n, seed)
    out["random_in_B"] = evaluate(env_b, None, eval_n, seed)

    # Experiment B: retention across a restart -------------------------------
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "model.json")
        learner.save(path)
        reloaded = Learner.load(path)
    out["after_restart_in_B"] = evaluate(env_b, reloaded, eval_n, seed)
    out["reloaded_stats"] = reloaded.stats()

    # Adaptation: fresh learner trained WITHOUT any checkbox requirement,
    # then the rule changes so submit requires the checkbox to be ticked.
    env_c = lambda: SimulatedApp("A", require_check_for_submit=True)  # noqa: E731
    adapt = Learner(mode="abstract")
    train(env_a(), adapt, 120, seed + 5,
          task_cycle=["submit_form", "open_settings"])
    out["changed_rules_before_retrain"] = evaluate(
        env_c, adapt, eval_n, seed, tasks=("submit_form",))
    train(env_c(), adapt, 60, seed + 1)
    out["changed_rules_after_retrain"] = evaluate(
        env_c, adapt, eval_n, seed, tasks=("submit_form",))

    # Experiment E -----------------------------------------------------------
    avg, peak = measure_idle_mb(2.0)
    out["resources"] = {"rss_now_mb": rss_mb(), "idle_avg_mb": avg,
                        "idle_peak_mb": peak, "target_idle_mb": 100}
    return out


def _fmt(name, r):
    return (f"{name:38s} success={r['success_rate']:.2f} "
            f"steps={r['avg_steps']:.1f} errors={r['errors']} "
            f"recovered={r.get('recovered_after_failure', 0)}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=150)
    ap.add_argument("--eval-n", type=int, default=30)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)
    r = run_all(args.episodes, args.eval_n, args.seed)
    print("== Experiments A/C/D (spec 18) ==")
    print(_fmt("A before experience (app A)", r["before_in_A"]))
    print(_fmt("A after experience (app A)", r["after_in_A"]))
    print(_fmt("C transfer  train A -> test B (abstract)", r["after_in_B_transfer"]))
    print(_fmt("C baseline  exact memoriser A -> B", r["exact_memoriser_in_B"]))
    print(_fmt("C baseline  random, no learning (B)", r["random_in_B"]))
    print(_fmt("B retention after restart (B)", r["after_restart_in_B"]))
    print(_fmt("changed rules, before retrain", r["changed_rules_before_retrain"]))
    print(_fmt("changed rules, after retrain", r["changed_rules_after_retrain"]))
    print("learner:", r["learner_stats"])
    print("== Experiment E: resources ==")
    print(r["resources"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
