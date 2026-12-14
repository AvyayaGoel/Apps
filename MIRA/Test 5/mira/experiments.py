"""Experiments A-J (spec section 18) for Mira Test 4. Reproducible, seeded.

Run:  python -m mira.experiments            (sim + file + code loop)
      python -m mira.experiments --real-notepad
          also drives the real Notepad app on this desktop (takes focus
          for a few seconds; writes only inside a temp sandbox).

Frozen evaluation everywhere: the learner records nothing while being
tested (Test 3 found and fixed that leakage; it stays fixed).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import tempfile

from .agent import Agent
from .code_loop import (closed_loop_fix, failure_signature,
                        run_unittests)
from .core import Mira, evaluate, train_on
from .enforcer import ensure_policy, save_policy
from .enforcer_server import start_in_thread
from .environments import FileSandbox, SimulatedApp2
from .learner import Learner
from .resource_monitor import rss_mb

GOALS = ("submit_form", "save_draft", "submit_and_save")


def _fmt(tag, res):
    return (f"{tag:<44} success={res['success_rate']:.2f} "
            f"({res['successes']}/{res['n']}) steps={res['avg_steps']:.1f} "
            f"errors={res['avg_errors']:.1f}")


def _make_project(root, add_impl, expect):
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "calc.py"), "w", encoding="utf-8") as f:
        f.write(f"def add(a, b):\n    {add_impl}\n\n\n"
                "def sub(a, b):\n    return a - b\n")
    with open(os.path.join(root, "test_calc.py"), "w", encoding="utf-8") as f:
        f.write("import unittest\nfrom calc import add, sub\n\n\n"
                "class T(unittest.TestCase):\n"
                "    def test_add(self):\n"
                f"        self.assertEqual(add(2, 3), {expect})\n\n"
                "    def test_sub(self):\n"
                "        self.assertEqual(sub(5, 3), 2)\n")


def _hash(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real-notepad", action="store_true",
                    help="also operate the real Notepad app (uses the desktop)")
    ap.add_argument("--real-apps", action="store_true",
                    help="also open/close a real installed app e.g. Spotify")
    args = ap.parse_args()

    print("Mira Test 4 experiments (seeded, frozen evaluation)")
    print(f"idle RSS at start: {rss_mb():.1f} MB (target <= 100 MB)")
    tmp = tempfile.mkdtemp(prefix="mira_test4_")
    print(f"temp dir: {tmp}\n")

    # ---- A: does experience change capability? ---------------------------
    learner = Learner(mode="learned")
    ev_before = evaluate(lambda: SimulatedApp2("A", seed=50), learner, 30, 100, GOALS)
    print(_fmt("A before experience (app A)", ev_before))
    train_on(SimulatedApp2("A", seed=7), learner, 120, seed=7, goals=GOALS)
    ev_a = evaluate(lambda: SimulatedApp2("A", seed=50), learner, 30, 100, GOALS)
    print(_fmt("A after experience (app A)", ev_a))
    selected = learner.select_features()
    print(f"G features selected from experience: {selected}")
    report = learner.feature_report()
    for k in sorted(report, key=lambda k: -report[k]):
        print(f"    gain[{k}] = {report[k]:.3f} nats")

    # ---- C: transfer A -> B, learned vs baselines -------------------------
    ev_b = evaluate(lambda: SimulatedApp2("B", seed=60), learner, 30, 200, GOALS)
    print(_fmt("C transfer train A -> test B (learned clues)", ev_b))
    for mode, label in (("exact", "exact memoriser (all clues)"),
                        ("none", "action-only (no context)")):
        base = Learner(mode=mode)
        train_on(SimulatedApp2("A", seed=7), base, 120, seed=7, goals=GOALS)
        ev = evaluate(lambda: SimulatedApp2("B", seed=60), base, 30, 200, GOALS)
        print(_fmt(f"C baseline {label} A -> B", ev))

    # ---- B: retention after restart ----------------------------------------
    model_path = os.path.join(tmp, "model.json")
    learner.save(model_path)
    reloaded = Learner.load(model_path)
    ev_b2 = evaluate(lambda: SimulatedApp2("B", seed=60), reloaded, 30, 200, GOALS)
    print(_fmt("B retention after restart (B)", ev_b2))

    # ---- F: delayed effect ---------------------------------------------------
    env = SimulatedApp2("B", seed=61)
    obs = env.reset("save_draft")
    sec = next(w for w in env.widgets if not w.is_primary)
    from .environments import Action as _A
    feats = env.feature_dict(obs, _A("click", sec.wid))
    delta, conf, sup = learner.predict_delayed(
        feats, env.action_sig(obs, _A("click", sec.wid)))
    print(f"F delayed model: lag={learner.delayed_lag} predicted delta={delta} "
          f"conf={conf:.2f} support={sup:.1f}")
    ev_save = evaluate(lambda: SimulatedApp2("B", seed=61), learner, 30, 300,
                       ("save_draft",))
    print(_fmt("F save_draft goal on B (async save)", ev_save))

    # ---- D: changed rules (variant C) -----------------------------------------
    ev_c_before = evaluate(lambda: SimulatedApp2("C", seed=70), learner, 30, 400, GOALS)
    print(_fmt("D changed rules C, before retrain", ev_c_before))
    train_on(SimulatedApp2("C", seed=71), learner, 100, seed=71, goals=GOALS)
    ev_c = evaluate(lambda: SimulatedApp2("C", seed=70), learner, 30, 400, GOALS)
    print(_fmt("D changed rules C, after retrain", ev_c))
    ev_a_again = evaluate(lambda: SimulatedApp2("A", seed=50), learner, 30, 100, GOALS)
    print(_fmt("D re-test old app A (forgetting check)", ev_a_again))

    # ---- H: real filesystem sandbox --------------------------------------------
    file_learner = Learner(mode="learned")
    env_a = FileSandbox(os.path.join(tmp, "fsA"), "A")
    train_on(env_a, file_learner, 30, seed=9, goals=("organise",))
    oks = 0
    for i in range(10):
        env_b = FileSandbox(os.path.join(tmp, f"fsB{i}"), "B")
        agent = Agent(env_b, file_learner, seed=10 + i)
        agent.run_episode("organise", learn=False)
        if env_b.verify_independently()["success"]:
            oks += 1
    print(f"H real-file sandbox transfer A->B (verified on disk): {oks}/10")

    # ---- gated setup (temp policy + enforcer thread) ----------------------------
    data_dir = os.path.join(tmp, "data")
    os.makedirs(data_dir)
    roots = [tmp]
    policy = ensure_policy(os.path.join(data_dir, "policy.json"), roots)
    policy["allow"]["process_execute"] = True
    policy["allow"]["computer_operate"] = True
    policy["allow"]["screen_observe"] = True
    for cat in ("process_execute", "computer_operate"):
        if cat in policy["require_approval"]:
            policy["require_approval"].remove(cat)
    save_policy(os.path.join(data_dir, "policy.json"), policy)
    server, _t = start_in_thread(data_dir)
    mira = Mira(data_dir=data_dir)

    # ---- J: closed-loop coding with learned repair ------------------------------
    try:
        p1 = os.path.join(tmp, "proj1")
        _make_project(p1, "return a - b", 5)  # wrong expected? no: add(2,3)=5, bug gives -1
        sig = failure_signature(run_unittests(p1)["tail"], p1)[0]
        mira.teach_repair(sig, "def add(a, b):\n    return a - b",
                          "def add(a, b):\n    return a + b")
        p2 = os.path.join(tmp, "proj2")
        _make_project(p2, "return a - b", 5)  # unseen project, same bug
        res = closed_loop_fix(p2, mira.enforcer, mira.memory, apply=True)
        print(f"J code loop on unseen proj2: status={res['status']} "
              f"sig={res.get('signature')} passed_after={res.get('after_passed')}")
        print(f"   proj2 tests now pass: {run_unittests(p2)['passed']}")
        p3 = os.path.join(tmp, "proj3")
        _make_project(p3, "return a * b", 5)  # different bug, untaught
        before_hash = _hash(os.path.join(p3, "calc.py"))
        res3 = closed_loop_fix(p3, mira.enforcer, mira.memory, apply=True)
        untouched = _hash(os.path.join(p3, "calc.py")) == before_hash
        print(f"J code loop on different bug (same test): status={res3['status']} "
              f"original untouched={untouched}")

        # ---- I: real Notepad (opt-in) -------------------------------------------
        if args.real_notepad:
            note_path = os.path.join(tmp, "sandbox", "hello.txt")
            out = mira.notepad_write(note_path, "Hello from Mira (Test 4)")
            print(f"I real Notepad: {out}")
            print(f"   file on disk: {open(note_path, encoding='utf-8-sig').read()!r}")
        else:
            print("I real Notepad: skipped (pass --real-notepad; takes desktop focus)")

        # ---- K: understanding paraphrases + teach-to-learn -----------------------
        from .nlu import Understanding
        suite = [
            ("So what can u do", "capabilities"),
            ("open spotify please", "open_app"),
            ("launch the calculator", "open_app"),
            ("what am i doing right now", "space_query"),
            ("what apps can you open", "app_list"),
            ("play some music", "play_music"),
            ("i am bored", "feeling_chat"),
            ("talk to me", "friend_chat"),
            ("how much ram are you using", "status"),
            ("find my notes folder", "find_file"),
        ]
        nlu = Understanding(mira.memory.nlu_examples())
        ok = sum(1 for phrase, want in suite if nlu.classify(phrase)[0] == want)
        print(f"K paraphrase understanding: {ok}/{len(suite)} intents correct")
        before, _c, _s = nlu.classify("blorp stuff oclock")
        mira.teach_phrase("blorp stuff oclock", "time")
        after, _c2, _s2 = Understanding(mira.memory.nlu_examples()).classify(
            "blorp stuff oclock")
        print(f"K teach-to-learn: 'blorp stuff oclock' before={before} "
              f"after_teaching={after} (persisted in memory: "
              f"{len(mira.memory.nlu_examples())} taught phrases)")

        # ---- L: space awareness (real snapshot, gated) -----------------------------
        snap, notes = mira.observe_space(force=True, store=True)
        fg = snap.get("foreground") or {}
        print(f"L space snapshot: foreground app={fg.get('app')!r} "
              f"title={str(fg.get('title'))[:60]!r} "
              f"windows_seen={len(snap.get('windows', []))} "
              f"hour={snap.get('hour')} idle={snap.get('idle_seconds')}s "
              f"notes={notes}")
        from .profile import infer_patterns
        synthetic = []
        for h in (19, 19, 20, 19, 20, 19):
            synthetic.append({"hour": h,
                              "foreground": {"app": "pycharm64.exe"},
                              "roots": []})
        pats = infer_patterns(synthetic)
        print(f"L profile inference on synthetic evenings: "
              f"{[(p['key'], p['text'], p['confidence']) for p in pats]}")

        # ---- M: generic real app (opt-in) ---------------------------------------------
        if args.real_apps:
            cat = mira.catalog()
            print(f"M discovered {len(cat)} installed apps")
            opened = mira.open_app("spotify")
            print(f"M open spotify: {opened.get('status')} entry={opened.get('entry')}")
            import time as _time
            _time.sleep(2)
            closed = mira.close_app("spotify")
            print(f"M close spotify: {closed.get('status')}")
        else:
            print("M real generic app: skipped (pass --real-apps)")
    finally:
        mira.close()
        server.shutdown()

    # ---- E: resources -------------------------------------------------------------
    print(f"E idle RSS after all work: {rss_mb():.1f} MB (target <= 100 MB); "
          f"temp disk used: {sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(tmp) for f in fs) / 1e6:.2f} MB")
    shutil.rmtree(tmp, ignore_errors=True)
    print("\ndone.")


if __name__ == "__main__":
    main()
