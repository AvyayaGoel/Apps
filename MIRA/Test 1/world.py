"""Practice apps. The agent sees flags and widget looks, never the hidden rules."""
import random

FLAGS = ["has_text", "selected", "clipboard", "duplicated", "saved", "dialog"]

# hidden concept: (needs, changes)
RULES = {
    "type": ({"dialog": 0}, {"has_text": 1, "saved": 0}),
    "select": ({"dialog": 0, "has_text": 1}, {"selected": 1}),
    "copy": ({"dialog": 0, "selected": 1}, {"clipboard": 1}),
    "paste": ({"dialog": 0, "clipboard": 1}, {"duplicated": 1, "saved": 0}),
    "save": ({"dialog": 0, "has_text": 1}, {"dialog": 1}),
    "ok": ({"dialog": 1}, {"dialog": 0, "saved": 1}),
    "clear": ({"dialog": 0, "has_text": 1},
              {"has_text": 0, "selected": 0, "duplicated": 0, "saved": 0}),
}
ICON = {"type": "pencil", "select": "marquee", "copy": "two-pages", "paste": "clipboard",
        "save": "disk", "ok": "tick", "clear": "bin"}
LABELS = {  # one word list per app
    "A": ["Write", "Select All", "Copy", "Paste", "Save", "OK", "Clear"],
    "B": ["Compose", "Mark All", "Copy", "Insert", "Store", "Confirm", "Erase"],
}
GOALS = {
    "write something": {"has_text": 1},
    "save the document": {"saved": 1},
    "copy the text": {"clipboard": 1},
    "duplicate the text": {"duplicated": 1},
    "duplicate and save": {"duplicated": 1, "saved": 1},
}


class App:
    def __init__(self, name, seed=0):
        rng = random.Random(f"{name}-{seed}")
        self.name = name
        self.widgets = {}  # id -> visible features
        self.hidden = {}  # id -> concept (agent never reads this)
        order = list(RULES)
        rng.shuffle(order)
        for i, concept in enumerate(order):
            wid = f"{name}:{i}"
            self.hidden[wid] = concept
            self.widgets[wid] = [
                "icon=" + ICON[concept],
                "label=" + LABELS[name][list(RULES).index(concept)],
                "colour=" + rng.choice(["grey", "blue", "green"]),  # distractor
            ]
        self.reset()

    def reset(self):
        self.state = dict.fromkeys(FLAGS, 0)

    def click(self, wid):
        needs, changes = RULES[self.hidden[wid]]
        if all(self.state[k] == v for k, v in needs.items()):
            self.state.update(changes)
        return dict(self.state)

    def update_swaps_buttons(self, a="save", b="clear"):
        """Simulates an app update: two buttons trade places but keep their position id."""
        ia = next(w for w, c in self.hidden.items() if c == a)
        ib = next(w for w, c in self.hidden.items() if c == b)
        self.hidden[ia], self.hidden[ib] = b, a
        self.widgets[ia], self.widgets[ib] = self.widgets[ib], self.widgets[ia]
