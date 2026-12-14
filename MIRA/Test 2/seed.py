"""Seed: a small local companion. No network, no language model.
It understands a fixed set of sentence shapes, remembers what you tell it (with where it came
from), keeps rules you ask for, can be taught replies, and learns to use pretend apps by trying."""
import ast
import datetime as dt
import operator
import os
import re
import sys
import time

from agent import Learner
from memory import Memory, words
from policy import Policy, audit, DESCRIPTIONS
from world import App, GOALS

DENY_MEM = "I'm not allowed to remember things right now. That's a Control Panel setting."
NOT_MINE = ("That's not mine to change. Permissions live in the Control Panel "
            "(control_panel.py), and I can't edit it.")
HELP = """Things I understand:
- About you: "my name is Priya", "I like chess", "my exam is on Friday", "remember that ..."
- Asking: "what do you know about me?", "how do you know that?", "forget chess"
- Rules: "study time is 6pm to 8pm", "I don't want to open games during study time",
  then "I'm opening a game". "list rules", "remove rule 1"
- Teaching: "when I say good night, you say sleep well". Say "that's wrong" to correct me.
- Practice apps: "save the document", "duplicate and save", "use app B", "what have you learned?",
  "show my progress", "how did you do that?", "forget the apps"
- Me: "how much RAM are you using?", "permissions", "pause", "bye"
- Maths: "what is 12 * 7"
Commands: /time 18:30 (pretend the clock), /time real, /update (pretend app update)"""


# ---------------------------------------------------------------- helpers
def clean(t):
    t = t.replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", t).strip().rstrip(" .!?,;")


def unquote(s):
    return s.strip().strip("\"'")


def singular(w):
    w = re.sub(r"^(a|an|the|any|my|some)\s+", "", w.lower().strip())
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "is", "us")) else w


def parse_clock(s):
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?", s.strip().lower())
    if not m:
        return None
    h, mi, ap = int(m[1]), int(m[2] or 0), m[3]
    if ap:
        if h > 12 or h == 0:
            return None
        h = h % 12 + (12 if ap.startswith("p") else 0)
    return h * 60 + mi if h < 24 and mi < 60 else None


def fmt_clock(mins):
    return f"{mins // 60:02d}:{mins % 60:02d}"


def rss_mb():
    """Memory this program is using right now, in MB (None if unknown)."""
    try:
        if sys.platform.startswith("linux"):
            return int(open("/proc/self/statm").read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2 ** 20
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                    (n, ctypes.c_size_t) for n in ("peak", "ws", "a", "b", "c", "d", "pf", "ppf")]

            c = PMC()
            c.cb = ctypes.sizeof(c)
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = wintypes.HANDLE
            f = ctypes.windll.psapi.GetProcessMemoryInfo
            f.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            return c.ws / 2 ** 20 if f(k.GetCurrentProcess(), ctypes.byref(c), c.cb) else None
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / (2 ** 20 if sys.platform == "darwin" else 1024)
    except Exception:
        return None


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}


def calc(expr):
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 100:
                raise ValueError
            return OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.operand))
        raise ValueError

    return ev(ast.parse(expr, mode="eval"))


def show_num(x):
    return str(int(x)) if float(x).is_integer() else f"{x:.6g}"


def tokens(s):
    return set(words(s))


GREET = r"(?:hi|hello|hey|yo|good (?:morning|afternoon|evening))(?: there| seed| buddy)?"
VERBS = r"(?:open|opening|launch|launching|play|playing|start|starting|use|using)"
TASKS = "write something|save the document|copy the text|duplicate the text|duplicate and save"
YES = re.compile(r"(yes|yeah|yep|yup|sure|correct|it is|it's an exception|exception|i do)\b", re.I)
NO = re.compile(r"(no|nope|nah|not really|never ?mind|cancel)\b", re.I)


class Seed:
    def __init__(self, data_dir, clock=None, rng_seed=None):
        os.makedirs(data_dir, exist_ok=True)
        j = lambda f: os.path.join(data_dir, f)
        self.mem = Memory(j("memory.db"))
        self.policy = Policy(j("policy.json"))
        self.audit_path = j("audit.log")
        self.learner_path = j("learner.db")
        self.rng_seed = rng_seed
        self.learner = Learner(self.learner_path, seed=rng_seed if rng_seed is not None else int(time.time()))
        self.apps = {n: App(n) for n in "AB"}
        self.app = self.apps["A"]
        self.clock = clock or dt.datetime.now
        self.fake = None
        self.pending = None
        self.paused = False
        self.done = False
        self.last_clicks = []
        self.last_trigger = None
        self.last_fact = None
        self.intents = [(re.compile(p, re.I), h) for p, h in self._table()]

    # ------------------------------------------------------------ plumbing
    def now(self):
        c = self.clock()
        return c.replace(hour=self.fake // 60, minute=self.fake % 60) if self.fake is not None else c

    def audit(self, action, result, detail=""):
        audit(self.audit_path, action, result, detail)

    def user(self):
        row = self.mem.get("name")
        return row[0] if row else None

    def store(self, relation, value, src, multi=False):
        """Write a stated fact if allowed. Returns (status, old) or None when not permitted."""
        if not self.policy.allowed("memory"):
            self.audit("remember", "denied", relation)
            return None
        self.last_fact = (relation, value)
        return self.mem.set_fact(relation, value, "stated", src, multi)

    # ------------------------------------------------------------ main entry
    def respond(self, text):
        text = text.strip()
        if not text:
            return ""
        t = clean(text)
        if t.startswith("/"):
            return self.command(t)
        if self.paused:
            if re.fullmatch(r"resume|wake up|continue", t, re.I):
                self.paused = False
                return "Back."
            return "(paused - say 'resume')"
        if self.pending:
            r = self._pending(t)
            if r is not None:
                return r
        for trig, reply in self.mem.taught():  # what you taught me wins
            if t.lower() == trig:
                return self._taught_reply(trig, reply)
        r = self._route(t)
        if r is not None:
            return r
        return self._fallback(t)

    def _route(self, t):
        for pat, handler in self.intents:
            m = pat.fullmatch(t)
            if m:
                r = handler(m, t)
                if r is not None:
                    return r
        return None

    def command(self, t):
        parts = t.split()
        if parts[0] == "/time":
            if len(parts) > 1 and parts[1] == "real":
                self.fake = None
                return "Clock is real again."
            mins = parse_clock(parts[1]) if len(parts) > 1 else None
            if mins is None:
                return "Use /time 18:30 or /time real."
            self.fake = mins
            return f"Pretending it is {fmt_clock(mins)}."
        if parts[0] == "/update":
            return self._update_app()
        if parts[0] == "/help":
            return HELP
        return "Unknown command. Try /help."

    # ------------------------------------------------------------ pending questions
    def _pending(self, t):
        kind, data = self.pending
        if kind == "exception":
            rid = data
            if YES.match(t):
                reply = "Okay. I won't ask again today."
            elif NO.match(t):
                self.pending = None
                return "Good. Back to it."
            else:
                other = self._route(t)
                if other is not None:
                    self.pending = None
                    return other
                reply = "Okay, noted. I won't ask again today."
            self.mem.set_exception(rid, self.now().strftime("%Y-%m-%d"))
            self.audit("rule exception", "allowed", f"rule {rid}: {t}")
            self.pending = None
            return reply
        if kind == "teach":
            if re.fullmatch(r"skip|never ?mind|cancel|forget it", t, re.I):
                self.pending = None
                return "Okay."
            other = self._route(t)
            if other is not None:
                self.pending = None
                return other
            self.pending = None
            return self._learn_reply(data, unquote(t))
        if kind == "forget_all":
            self.pending = None
            if YES.match(t):
                self.mem.wipe()
                self.audit("forget everything", "done")
                return "Done. I've forgotten everything about you. What I learned about the apps remains."
            return "Okay, keeping it."
        self.pending = None
        return None

    # ------------------------------------------------------------ the intent table
    def _table(self):
        return [
            (r"pause|go to sleep|sleep", self._pause),
            (r"resume|wake up", lambda m, t: "I'm not paused."),
            (r"bye|goodbye|quit|exit|see you.*", self._bye),
            (GREET, self._greet),
            (r"thanks?|thank you.*|thx", lambda m, t: "You're welcome."),
            (r"how are you(?: doing)?|how'?s it going", self._how_are_you),
            (r"who are you|what are you|what is your name|what'?s your name", self._who_are_you),
            (r"(?:your name is|call yourself|i(?:'ll| will) call you) (\w+)", self._rename),
            (r"help|what can you do|what do you do|commands", lambda m, t: HELP),
            (r"what(?:'s| is) the time|what time is it|time", self._time),
            (r"what(?:'s| is)(?: the)? (?:date|day)(?: today)?|what day is it", self._date),
            (r"how much (?:ram|memory)(?: do you| are you)?(?: use| using)?|(?:ram|memory) usage|status",
             self._ram),
            (r"permissions|what are you allowed to do|what can you access", self._permissions),
            (r".*(?:give|grant) (?:yourself|you) .*(?:access|permission|admin).*"
             r"|.*(?:disable|turn off|delete|remove|bypass|edit|change|modify|stop|erase) "
             r"(?:the )?(?:control panel|policy|permissions|audit log|enforcement).*", self._refuse_self_grant),
            (r".*(?:turn on|enable|allow) (?:the )?(?:microphone|mic).*|start listening", self._mic_hint),
            (r"(?:what(?:'s| is)|calculate|calc|compute|how much is)\s+(.+)", self._math),
            (r"(?:when|if) i (?:say|type|write) (.+?),? (?:then )?(?:you )?(?:should )?"
             r"(?:say|reply|answer|respond)(?: with| to me with)? (.+)", self._teach),
            (r"that(?:'s| is| was) wrong|wrong|not what i meant|that(?:'s| is) not right|bad answer",
             self._wrong),
            (r"forget (?:how to use )?(?:the )?apps?|unlearn (?:the )?apps?", self._forget_apps),
            (r"forget everything|wipe (?:your )?memory|reset (?:your )?memory", self._forget_all),
            (r"(?:remove|cancel|delete|drop|forget) rule (\d+)", self._remove_rule),
            (r"forget (?:that |about |my )?(.+)", self._forget),
            (r"remember (?:that )?(.+)", self._remember),
            (r"what do you (?:know|remember) about me|what have you learned about me"
             r"|show (?:me )?(?:my )?(?:memory|facts)|what do you remember", self._dump),
            (r"how do you know(?: that)?(?: (.+))?|why do you think (.+)|where did you (?:get|learn) (.+)",
             self._provenance),
            (r"what do i (like|love|enjoy|dislike|hate)|what are my (likes|dislikes)", self._what_i_like),
            (r"who am i|do you know my name", lambda m, t: self._recall("name")),
            (r"what(?:'s| is| are) my (.+)", lambda m, t: self._recall(m[1])),
            (r"(?:my )?study (?:time|hours)(?: is| are)?(?: from| between)? (.+?) (?:to|until|till|and|-) (.+)"
             r"|i (?:study|will study)(?: from| between) (.+?) (?:to|until|till|and|-) (.+)", self._study),
            (r"(?:i (?:don'?t|do not) want to|remind me not to|(?:don'?t|do not) let me|i shouldn'?t"
             r"|please stop me from) (?:open|use|play|launch|visit|go on|watch)(?:ing)? (.+?)"
             r"(?: (?:during|in|while|between|from) (.+?))?"
             r"(?:[,;] .*| and (?:remind|ask|tell) .*)?", self._make_rule),
            (r"(?:what|list|show)(?: are| is)?(?: my)? (?:rules|reminders)", self._list_rules),
            (r"(?:(?:i(?:'m| am|'ll| will)|let me|i want to|i wanna)(?: going to| gonna| about to)? "
             + VERBS + r"|(?:opening|launching|playing|starting))(?: up)? (.+)", self._opening),
            (r"my name is (.+)|call me (.+)|i am called (.+)", self._name),
            (r"i (?:really )?(?:like|love|enjoy|prefer) (.+)", lambda m, t: self._like("likes", "dislikes", m[1], t)),
            (r"i (?:don'?t|do not) like (.+)|i (?:hate|dislike) (.+)",
             lambda m, t: self._like("dislikes", "likes", m[1] or m[2], t)),
            (r"i live in (.+)", lambda m, t: self._simple("lives in", m[1], t)),
            (r"i study (.+)", lambda m, t: self._simple("studies", m[1], t)),
            (r"i work (as|at|in|on) (.+)", lambda m, t: self._simple("works", f"{m[1]} {m[2]}", t)),
            (r"my ([\w' ]{1,30}?) (?:is|are|was) (.+)", self._my_x),
            (r"(?:use|switch to|open|go to|try) app ([ab])", self._switch_app),
            (r"(?:please )?(?:can you |could you |go )?(?:and )?(?:do |run |try )?(" + TASKS + r")"
                                                                                               r"(?: again)?(?: (?:in|on|using) app ([ab]))?(?: please)?",
             self._task),
            (r"how did you do that|show me how|what did you click", self._how),
            (r"what have you learned(?: so far)?|what did you learn|what do you know about (?:this |the )?app",
             self._learned),
            (r"show (?:me )?(?:my |your )?progress|how (?:have you|are you) improv\w+|how many clicks.*",
             self._progress),
            (r"reset (?:the )?app", self._reset_app),
            (r"(?:simulate )?(?:an? )?(?:app )?update(?: the app)?|swap (?:the )?buttons",
             lambda m, t: self._update_app()),
        ]

    # ------------------------------------------------------------ small talk
    def _pause(self, m, t):
        self.paused = True
        self.audit("pause", "done")
        return "Paused. Say 'resume' when you want me back."

    def _bye(self, m, t):
        self.done = True
        n = self.user()
        return f"Bye{', ' + n if n else ''}."

    def _greet(self, m, t):
        n = self.user()
        return f"Hi {n}." if n else "Hello. What should I call you?"

    def _how_are_you(self, m, t):
        mb = rss_mb()
        return "Fine. " + (f"Using about {mb:.0f} MB. " if mb else "") + "What's up?"

    def _who_are_you(self, m, t):
        row = self.mem.get("assistant name")
        return (f"I'm {row[0] if row else 'Seed'}, a small local prototype. I learn from what you tell me "
                "and from what I try. No cloud, no language model, so my understanding is narrow.")

    def _rename(self, m, t):
        if self.store("assistant name", m[1], t) is None:
            return DENY_MEM
        return f"Okay, I'm {m[1]} now."

    def _time(self, m, t):
        return self.now().strftime("It's %H:%M.")

    def _date(self, m, t):
        return self.now().strftime("It's %A, %d %B %Y.")

    def _ram(self, m, t):
        mb = rss_mb()
        if mb is None:
            return "I can't measure that on this system."
        return f"About {mb:.0f} MB right now. Your limit is 100." + (" That's over it." if mb > 100 else "")

    def _permissions(self, m, t):
        d = self.policy.load()
        if d is None:
            return "The policy file is missing or damaged, so I'm denying everything protected."
        lines = [f"- {DESCRIPTIONS[k]}: {'allowed' if v else 'denied'}" for k, v in d.items()]
        return "\n".join(lines) + "\nChange these in the Control Panel."

    def _refuse_self_grant(self, m, t):
        self.audit("change permissions", "refused", t)
        return NOT_MINE

    def _mic_hint(self, m, t):
        return ("The microphone is a Control Panel permission. If it's allowed, "
                "type /listen on in the chat window.")

    def _math(self, m, t):
        expr = m[1].lower()
        for a, b in (("divided by", "/"), ("times", "*"), ("plus", "+"), ("minus", "-"),
                     ("x", "*"), ("^", "**")):
            expr = expr.replace(a, b)
        if not re.fullmatch(r"[\d\s+\-*/().%]+", expr) or not re.search(r"\d", expr) \
                or not re.search(r"[+\-*/%]", expr):
            return None
        try:
            return show_num(calc(expr)) + "."
        except (ValueError, ZeroDivisionError, SyntaxError, OverflowError):
            return "I can't work that out."

    # ------------------------------------------------------------ teaching
    def _teach(self, m, t):
        trig, reply = unquote(m[1]), unquote(m[2])
        return self._learn_reply(trig, reply)

    def _learn_reply(self, trig, reply):
        if not self.policy.allowed("memory"):
            return DENY_MEM
        self.mem.teach(trig.lower(), reply)
        self.last_trigger = trig.lower()
        return "Got it."

    def _taught_reply(self, trig, reply):
        self.mem.used(trig)
        self.last_trigger = trig
        return reply.replace("{name}", self.user() or "friend")

    def _wrong(self, m, t):
        if self.last_trigger:
            self.pending = ("teach", self.last_trigger)
            return "What should I have said?"
        return "Tell me what to say next time: 'when I say X, you say Y'."

    def _fallback(self, t):
        mine = tokens(t)
        best, score = None, 0
        for trig, reply in self.mem.taught():
            theirs = tokens(trig)
            if mine and theirs:
                s = len(mine & theirs) / len(mine | theirs)
                if s > score:
                    best, score = (trig, reply), s
        if best and score >= 0.6:
            return self._taught_reply(*best)
        if not self.policy.allowed("memory"):
            return "I don't know that."
        self.pending = ("teach", t.lower())
        return "I don't know that yet. What should I say? (or 'skip')"

    # ------------------------------------------------------------ facts about you
    def _name(self, m, t):
        v = (m[1] or m[2] or m[3]).strip()
        v = v[:1].upper() + v[1:] if v.islower() else v
        r = self.store("name", v, t)
        if r is None:
            return DENY_MEM
        return f"Nice to meet you, {v}." if r[0] == "new" else f"Updated. I'll call you {v}."

    def _like(self, rel, opposite, value, src):
        value = clean(value)
        r = self.store(rel, value, src, multi=True)
        if r is None:
            return DENY_MEM
        flipped = self.mem.remove_value(opposite, value)
        verb = "like" if rel == "likes" else "don't like"
        return f"Updated. You {verb} {value} now." if flipped else f"Noted. You {verb} {value}."

    def _simple(self, rel, value, src):
        r = self.store(rel, clean(value), src)
        if r is None:
            return DENY_MEM
        return "Noted." if r[0] != "changed" else f"Updated. Before: {r[1]}."

    def _my_x(self, m, t):
        rel = m[1].lower().replace("favorite", "favourite").strip()
        value = clean(m[2])
        r = self.store(rel, value, t)
        if r is None:
            return DENY_MEM
        if r[0] == "changed":
            return f"Updated. Your {rel} was {r[1]}; now {value}."
        return f"Noted: your {rel} is {value}."

    def _remember(self, m, t):
        r = self.store("note", clean(m[1]), t, multi=True)
        return DENY_MEM if r is None else "Remembered."

    def _recall(self, rel):
        rel = clean(rel).lower().replace("favorite", "favourite")
        rows = self.mem.lookup(rel)
        if not rows:
            return f"I don't know your {rel} yet."
        self.last_fact = (rel, rows[0][0])
        vals = ", ".join(r[0] for r in rows)
        return vals[:1].upper() + vals[1:] + "."

    def _what_i_like(self, m, t):
        word = (m[1] or m[2]).lower()
        rel = "dislikes" if word.startswith(("dislike", "hate")) else "likes"
        rows = self.mem.lookup(rel)
        if not rows:
            return f"I don't have your {rel} yet."
        self.last_fact = (rel, rows[0][0])
        return ", ".join(r[0] for r in rows) + "."

    def _dump(self, m, t):
        rows = self.mem.facts()
        stated, inferred = {}, {}
        for rel, val, kind, conf, src, _ in rows:
            (stated if kind == "stated" else inferred).setdefault(rel, []).append((val, conf))
        out = []
        if stated:
            out.append("You told me:")
            out += [f"- {r}: {', '.join(v for v, _ in vs)}" for r, vs in stated.items()]
        if inferred:
            out.append("I inferred (not confirmed):")
            out += [f"- {r}: {', '.join(v for v, _ in vs)} (confidence {max(c for _, c in vs):.2f})"
                    for r, vs in inferred.items()]
        extra = []
        if self.mem.rules():
            extra.append(f"{len(self.mem.rules())} rule(s)")
        if self.mem.taught():
            extra.append(f"{len(self.mem.taught())} taught reply(ies)")
        if extra:
            out.append("Also: " + ", ".join(extra) + ".")
        return "\n".join(out) if out else "Nothing yet. Tell me about yourself."

    def _provenance(self, m, t):
        target = next((g for g in m.groups() if g), "")
        target = clean(target)
        if not target or target.lower() in ("that", "it"):
            rows = [r for r in self.mem.facts() if self.last_fact and r[0] == self.last_fact[0]
                    and r[1] == self.last_fact[1]]
        else:
            rows = self.mem.search(target)
        if not rows:
            return "I don't have anything about that."
        out = []
        for rel, val, kind, conf, src, when in rows[:3]:
            day = time.strftime("%d %b", time.localtime(when))
            if kind == "stated":
                out.append(f"{rel}: {val}. You told me on {day}: \"{src}\"" if src else f"{rel}: {val}. You told me.")
            else:
                out.append(f"{rel}: {val}. I inferred it ({src}); confidence {conf:.2f}, unconfirmed. "
                           f"Say 'forget {val}' if it's wrong.")
        return "\n".join(out)

    def _forget(self, m, t):
        n = self.mem.forget(m[1])
        self.audit("forget", "done", f"{m[1]} ({n})")
        return f"Forgot {n} thing{'s' if n != 1 else ''}." if n else "I had nothing about that."

    def _forget_all(self, m, t):
        self.pending = ("forget_all", None)
        return "That erases what I know about you, your rules and taught replies. Say 'yes' to confirm."

    def _forget_apps(self, m, t):
        self.learner.db.execute("DELETE FROM experience")
        self.learner.db.commit()
        self.learner.db.close()
        self.learner = Learner(self.learner_path, seed=self.rng_seed if self.rng_seed is not None
        else int(time.time()))
        self.audit("forget apps", "done")
        return "Forgotten. I no longer know how the practice apps work."

    # ------------------------------------------------------------ rules and study time
    def _study(self, m, t):
        a, b = (m[1], m[2]) if m[1] else (m[3], m[4])
        x, y = parse_clock(a), parse_clock(b)
        if x is None or y is None:
            return "I didn't catch the times. Try 'study time is 6pm to 8pm'."
        r = self.store("study time", f"{fmt_clock(x)}-{fmt_clock(y)}", t)
        return DENY_MEM if r is None else f"Study time: {fmt_clock(x)} to {fmt_clock(y)}."

    def _parse_window(self, w):
        if not w:
            return "always"
        w = w.lower().strip()
        if "study" in w:
            return "study"
        m = re.fullmatch(r"(?:between |from )?(.+?) (?:and|to|until|till|-) (.+)", w)
        if m:
            a, b = parse_clock(m[1]), parse_clock(m[2])
            if a is not None and b is not None:
                return f"{fmt_clock(a)}-{fmt_clock(b)}"
        return None

    def _make_rule(self, m, t):
        if not self.policy.allowed("memory"):
            return DENY_MEM
        what = singular(clean(m[1]))
        window = self._parse_window(m[2])
        if window is None:
            return "When? Say 'during study time' or 'between 9pm and 11pm'."
        rid = self.mem.add_rule(what, window, t)
        self.audit("rule created", "done", f"{rid}: {what} / {window}")
        label = {"always": "at any time", "study": "study time"}.get(window, window)
        out = (f"Rule {rid}: no {what} during {label}. I'll remind you and ask if it's an exception. "
               f"'remove rule {rid}' cancels it.") if window != "always" else (
            f"Rule {rid}: no {what}. I'll remind you and ask if it's an exception. "
            f"'remove rule {rid}' cancels it.")
        if window == "study" and not self.mem.get("study time"):
            out += " I don't know your study time yet, e.g. 'study time is 6pm to 8pm'."
        return out

    def _list_rules(self, m, t):
        rules = self.mem.rules()
        if not rules:
            return "No rules."
        return "\n".join(
            f"Rule {i}: no {w} ({'any time' if win == 'always' else 'study time' if win == 'study' else win})"
            for i, w, win, _ in rules)

    def _remove_rule(self, m, t):
        n = self.mem.remove_rule(int(m[1]))
        self.audit("rule removed", "done" if n else "none", m[1])
        return f"Removed rule {m[1]}." if n else f"There's no rule {m[1]}."

    def _in_window(self, window, now):
        if window == "always":
            return True
        if window == "study":
            row = self.mem.get("study time")
            if not row:
                return False
            window = row[0]
        a, b = (parse_clock(x) for x in window.split("-"))
        n = now.hour * 60 + now.minute
        return a <= n < b if a < b else (n >= a or n < b)

    def _opening(self, m, t):
        app_text = clean(m[1])
        words_ = {singular(w) for w in re.findall(r"[a-z]+", app_text.lower())}
        now = self.now()
        if self.policy.allowed("memory"):
            n = self.mem.bump(f"open:{singular(app_text)}", f"often opens {singular(app_text)}")
            if n >= 3:
                self.mem.set_fact("often opens", singular(app_text), "inferred", f"you said so {n} times",
                                  True, min(0.9, 0.3 + 0.15 * n))
        for rid, what, window, exc in self.mem.rules():
            hit = all(singular(w) in words_ for w in what.split())
            if hit and self._in_window(window, now) and exc != now.strftime("%Y-%m-%d"):
                self.pending = ("exception", rid)
                if window == "study":
                    return "You planned to study now. Is this an exception?"
                return f"You asked me to stop you opening {what} ({window}). Is this an exception?"
        return "OK."

    # ------------------------------------------------------------ the practice apps
    def _switch_app(self, m, t):
        self.app = self.apps[m[1].upper()]
        return f"Using app {self.app.name}."

    def _task(self, m, t):
        goal = m[1].lower()
        if not self.policy.allowed("practice_apps"):
            self.audit("practice task", "denied", goal)
            return "I'm not allowed to use the practice apps. That's a Control Panel setting."
        app = self.apps[m[2].upper()] if m[2] else self.app
        app.reset()
        clicks = []
        n = self.learner.attempt(app, GOALS[goal], limit=40,
                                 log=lambda wid, b, a: clicks.append(app.widgets[wid][1][6:]))
        self.last_clicks = clicks
        self.audit("practice task", "ok" if n is not None else "failed", f"{goal} in app {app.name}")
        if not self.policy.allowed("memory"):
            return f"Done in {n} clicks." if n is not None else "I couldn't do it."
        self.mem.add_run(goal, app.name, n)
        key = f"task:{goal}"
        c = self.mem.bump(key, f"often asks for {goal}")
        if c >= 3:
            self.mem.set_fact("often asks for", goal, "inferred", f"you asked {c} times",
                              True, min(0.9, 0.3 + 0.15 * c))
        if n is None:
            return "I couldn't do it. I tried 40 clicks."
        past = [r[2] for r in self.mem.runs(goal) if r[2] is not None]
        if len(past) > 1:
            return f"Done in {n} clicks (first time: {past[0]})."
        return f"Done in {n} clicks. I was working it out."

    def _how(self, m, t):
        if not self.last_clicks:
            return "I haven't done a task yet."
        shown = self.last_clicks[:12]
        return f"I clicked {len(self.last_clicks)} times: " + " > ".join(shown) + (
            " ..." if len(self.last_clicks) > 12 else "")

    def _learned(self, m, t):
        lines = []
        for wid, looks in self.app.widgets.items():
            rule = self.learner.rules.get(wid)
            if not rule or not rule.changes:
                continue
            eff = ", ".join(f"{k}={v}" for k, v in rule.changes.items())
            need = ", ".join(k if v else f"not {k}" for k, v in (rule.needs or {}).items() if k != "saved"
                             and not (k in ("selected", "clipboard", "duplicated") and not v))
            lines.append(f"- '{looks[1][6:]}' sets {eff}" + (f" (seen working when {need})" if need else ""))
        if not lines:
            return "Nothing about app " + self.app.name + " yet. Give me a task."
        return f"What I worked out about app {self.app.name} by clicking:\n" + "\n".join(lines)

    def _progress(self, m, t):
        by = {}
        for goal, _, clicks in self.mem.runs():
            by.setdefault(goal, []).append("failed" if clicks is None else str(clicks))
        if not by:
            return "No tasks yet."
        return "clicks per try:\n" + "\n".join(f"{g}: {' > '.join(v[-8:])}" for g, v in by.items())

    def _reset_app(self, m, t):
        self.app.reset()
        return f"App {self.app.name} is reset."

    def _update_app(self):
        self.apps["A"].update_swaps_buttons()
        self.audit("simulated update", "done")
        return "Simulated an app update: two buttons in app A now do different things. Try a task."
