"""Learns what clicking does, from nothing but before/after observations."""
import heapq, json, random, sqlite3
from itertools import count


class Rule:
    """What one clue (a widget, an icon, a word) has been seen to do."""

    def __init__(self):
        self.changes = {}  # flag -> value it became
        self.needs = None  # flags that were the same in every successful click (may be too specific)
        self.evidence = {}  # flag -> how strongly failed clicks point at it as a real requirement
        self.wins = 0

    def cost(self, state):
        """Planning cost of unmet conditions: heavy only for ones that failures have implicated."""
        return sum(3 if self.evidence.get(k, 0) >= 1 else 0.5
                   for k, v in self.needs.items() if state[k] != v)

    def success(self, before, after):
        self.changes.update({k: v for k, v in after.items() if before[k] != v})
        self.needs = dict(before) if self.needs is None else {
            k: v for k, v in self.needs.items() if before[k] == v}
        self.wins += 1


class Learner:
    def __init__(self, db=":memory:", transfer=True, seed=0):
        self.rng = random.Random(seed)
        self.transfer = transfer
        self.db = sqlite3.connect(db)
        self.db.execute("CREATE TABLE IF NOT EXISTS experience"
                        "(id INTEGER PRIMARY KEY, widget TEXT, looks TEXT, before TEXT, after TEXT)")
        self.rules = {}
        self.tried = set()  # (button, situation) pairs ever tried, across all sessions
        for w, l, b, a in self.db.execute(
                "SELECT widget, looks, before, after FROM experience ORDER BY id").fetchall():
            b, a = json.loads(b), json.loads(a)
            self.tried.add((w, tuple(b.values())))
            self._learn(w, json.loads(l), b, a)

    # ---- learning -------------------------------------------------------
    def _learn(self, wid, looks, before, after):
        if before == after:
            # It should have worked here (every condition I'd seen was met) and did nothing:
            # the button must have changed, so drop what I believed about it.
            stale = self.rules.get(wid)
            if stale and stale.needs is not None:
                unmet = [k for k, v in stale.needs.items() if before[k] != v]
                if not unmet:
                    del self.rules[wid]
                else:  # something unmet is probably why it did nothing; share the blame
                    for k in unmet:
                        stale.evidence[k] = stale.evidence.get(k, 0) + 1 / len(unmet)
            return
        own = self.rules.get(wid)
        delta = {k: v for k, v in after.items() if before[k] != v}
        # Surprise: this widget used to do something else, so drop the old belief.
        if own and (not delta.keys() & own.changes.keys()
                    or any(own.changes.get(k, v) != v for k, v in delta.items())):
            del self.rules[wid]
        for key in [wid] + looks:
            self.rules.setdefault(key, Rule()).success(before, after)

    def remember(self, wid, looks, before, after):
        self.tried.add((wid, tuple(before.values())))
        self._learn(wid, looks, before, after)
        self.db.execute("INSERT INTO experience(widget, looks, before, after) VALUES(?,?,?,?)",
                        (wid, json.dumps(looks), json.dumps(before), json.dumps(after)))

    def belief(self, wid, looks):
        """Own experience first; otherwise guess from how the widget looks."""
        if wid in self.rules:
            return self.rules[wid]
        if not self.transfer:
            return None
        clues = [(self.rules[x], x) for x in looks
                 if x in self.rules and not x.startswith("colour=")]
        # NOTE: colour is excluded by hand; learning which clues matter is future work.
        return max(clues, key=lambda c: c[0].wins)[0] if clues else None

    # ---- planning -------------------------------------------------------
    def plan(self, app, goal, failed):
        start = dict(app.state)
        tie = count()
        queue = [(0, next(tie), start, [])]
        seen = set()
        while queue:
            cost, _, state, path = heapq.heappop(queue)
            if all(state[k] == v for k, v in goal.items()):
                return path
            key = tuple(state.values())
            if key in seen or len(path) > 8:
                continue
            seen.add(key)
            for wid, looks in app.widgets.items():
                rule = self.belief(wid, looks)
                if rule is None or (wid, tuple(state.values())) in failed:
                    continue
                new = {**state, **rule.changes}
                if new == state:
                    continue
                heapq.heappush(queue, (cost + 1 + rule.cost(state), next(tie), new, path + [wid]))
        return None

    def explore(self, app, failed, tried):
        """Directed curiosity: use what is known to reach a situation where a button I know
        nothing about has never been tried, then try it there."""
        unknown = [w for w, looks in app.widgets.items() if self.belief(w, looks) is None]
        tie = count()
        queue = [(0, next(tie), dict(app.state), [])]
        seen = set()
        while queue:
            cost, _, state, path = heapq.heappop(queue)
            key = tuple(state.values())
            if key in seen or len(path) > 6:
                continue
            seen.add(key)
            for w in unknown:
                if (w, key) not in self.tried and (w, key) not in tried:
                    return path + [w]
            for wid, looks in app.widgets.items():
                rule = self.belief(wid, looks)
                if rule is None or (wid, key) in failed:
                    continue
                new = {**state, **rule.changes}
                if new == state:
                    continue
                heapq.heappush(queue, (cost + 1 + rule.cost(state), next(tie), new, path + [wid]))
        return None

    def choose(self, app, goal, failed, tried):
        path = self.plan(app, goal, failed)
        if path:
            return path[0]
        path = self.explore(app, failed, tried)
        if path:
            return path[0]
        # No idea how: experiment, preferring things not yet tried in this situation.
        here = tuple(app.state.values())
        fresh = [w for w in app.widgets if (w, here) not in tried]
        return self.rng.choice(fresh or list(app.widgets))

    def attempt(self, app, goal, limit=40, log=None):
        """Try to reach goal. Returns clicks used, or None if it gave up."""
        failed, tried = set(), set()
        for step in range(limit + 1):
            if all(app.state[k] == v for k, v in goal.items()):
                self.db.commit()
                return step
            if step == limit:
                break
            wid = self.choose(app, goal, failed, tried)
            before = dict(app.state)
            after = app.click(wid)
            here = (wid, tuple(before.values()))
            tried.add(here)
            if before == after:
                failed.add(here)  # don't repeat a click that did nothing
            self.remember(wid, app.widgets[wid], before, after)
            if log:
                log(wid, before, after)
        self.db.commit()
        return None


class RandomClicker:
    def __init__(self, seed=0):
        self.rng = random.Random(seed)

    def attempt(self, app, goal, limit=40):
        for step in range(limit + 1):
            if all(app.state[k] == v for k, v in goal.items()):
                return step
            if step < limit:
                app.click(self.rng.choice(list(app.widgets)))


class MacroRecorder(RandomClicker):
    """Stores successful click sequences and replays them. No understanding."""

    def __init__(self, seed=0):
        super().__init__(seed)
        self.macros = {}

    def attempt(self, app, goal, limit=40):
        key = (app.name, tuple(sorted(goal.items())))
        queue, done = list(self.macros.get(key, [])), []
        for step in range(limit + 1):
            if all(app.state[k] == v for k, v in goal.items()):
                self.macros[key] = done
                return step
            if step < limit:
                wid = queue.pop(0) if queue else self.rng.choice(list(app.widgets))
                app.click(wid)
                done.append(wid)
