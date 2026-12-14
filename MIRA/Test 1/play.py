"""Give the AI tasks and watch it work. Its memory persists in memory.db."""
from agent import Learner
from world import App, GOALS

ai = Learner("memory.db")
apps = {n: App(n) for n in "AB"}
app = apps["A"]
names = list(GOALS)


def show(wid, before, after):
    looks = app.widgets[wid]
    changed = ", ".join(f"{k}={v}" for k, v in after.items() if before[k] != v) or "nothing happened"
    print(f"  click '{looks[1][6:]}' [{looks[0][5:]}] -> {changed}")


while True:
    print(f"\nApp {app.name}.  " + "  ".join(f"{i + 1}) {g}" for i, g in enumerate(names)))
    try:
        cmd = input("number = task, s = switch app, r = reset app, q = quit > ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        break
    if cmd == "q":
        break
    if cmd == "s":
        app = apps["B" if app.name == "A" else "A"]
    elif cmd == "r":
        app.reset()
    elif cmd.isdigit() and 0 < int(cmd) <= len(names):
        used = ai.attempt(app, GOALS[names[int(cmd) - 1]], log=show)
        print("  gave up" if used is None else f"  done in {used} clicks (verified)")
