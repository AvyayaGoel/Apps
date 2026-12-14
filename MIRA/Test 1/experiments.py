import os, random, statistics, sys, tempfile
from agent import Learner, MacroRecorder, RandomClicker
from world import App, GOALS

LIMIT = 12  # clicks allowed per test task
SEEDS = range(30)


def practice(agent, app, seed, episodes=60):
    rng = random.Random(seed)
    for _ in range(episodes):
        app.reset()
        agent.attempt(app, rng.choice(list(GOALS.values())), 40)


def test(agent, app, seed):
    """Success rate on every goal, starting from states reached by random clicks."""
    rng = random.Random(1000 + seed)
    wins = total = 0
    for goal in GOALS.values():
        for _ in range(4):
            app.reset()
            for _ in range(rng.randint(1, 6)):
                app.click(rng.choice(list(app.widgets)))
            wins += agent.attempt(app, goal, LIMIT) is not None
            total += 1
    return wins / total


def first_try(agent, app):
    """First contact with an app: each goal once, from a clean start."""
    wins = 0
    for goal in GOALS.values():
        app.reset()
        wins += agent.attempt(app, goal, LIMIT) is not None
    return wins / len(GOALS)


def run():
    makers = {
        "random clicker": lambda s: RandomClicker(s),
        "macro recorder": lambda s: MacroRecorder(s),
        "learner, no transfer": lambda s: Learner(transfer=False, seed=s),
        "learner": lambda s: Learner(seed=s),
    }
    rows = {n: [[], [], [], []] for n in makers}
    for name, make in makers.items():
        for s in SEEDS:
            a, b = App("A", s), App("B", s)
            agent = make(s)
            rows[name][0].append(test(make(s), a, s))  # untrained
            practice(agent, a, s)
            rows[name][1].append(test(agent, a, s))  # after practice
            rows[name][2].append(first_try(agent, b))  # unfamiliar app
            a.update_swaps_buttons()
            rows[name][3].append(test(agent, a, s))  # after app update
    print(f"Success within {LIMIT} clicks, average of {len(SEEDS)} runs\n")
    print(f"{'agent':22}{'untrained':>11}{'practised':>11}{'new app':>11}{'updated app':>13}")
    for name, cols in rows.items():
        v = [f"{100 * statistics.mean(c):.0f}%" for c in cols]
        print(f"{name:22}{v[0]:>11}{v[1]:>11}{v[2]:>11}{v[3]:>13}")

    # Retention: practise A, restart, practise B, restart, test A again
    kept = []
    for s in SEEDS:
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "memory.db")
            a, b = App("A", s), App("B", s)
            m = Learner(path, seed=s);
            practice(m, a, s);
            m.db.close()
            m = Learner(path, seed=s);
            practice(m, b, s);
            m.db.close()
            m = Learner(path, seed=s);
            kept.append(test(m, a, s));
            m.db.close()
    print(f"\nApp A after two restarts and learning app B: {100 * statistics.mean(kept):.0f}%")
    # Honesty check: how much of the transfer is just matching icons and words?
    for title, hide in [("different icons", ("icon=",)),
                        ("different icons and words", ("icon=", "label="))]:
        scores = []
        for s in SEEDS:
            a, b = App("A", s), App("B", s)
            for w, looks in b.widgets.items():
                b.widgets[w] = [x + "-unfamiliar" if x.startswith(hide) else x for x in looks]
            m = Learner(seed=s);
            practice(m, a, s);
            scores.append(first_try(m, b))
        print(f"New app with {title}: {100 * statistics.mean(scores):.0f}%")
    print(f"Peak memory of this whole run: {peak_mb()}")


def peak_mb():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in
                ("peak", "ws", "a", "b", "c", "d", "pf", "ppf")]

        c = PMC();
        c.cb = ctypes.sizeof(c)
        k = ctypes.windll.kernel32;
        k.GetCurrentProcess.restype = wintypes.HANDLE
        f = ctypes.windll.psapi.GetProcessMemoryInfo
        f.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        if not f(k.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return "unavailable"
        return f"{c.peak / 2 ** 20:.0f} MB"
    import resource
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return f"{r / (2 ** 20 if sys.platform == 'darwin' else 1024):.0f} MB"


if __name__ == "__main__":
    run()
