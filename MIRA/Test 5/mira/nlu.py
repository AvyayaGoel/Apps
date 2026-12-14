"""Understanding layer (Test 5): what did the user MEAN?

Test 4 matched exact phrases, so "so what can u do" and "open Spotify"
both fell through to "Nothing noted." Test 5 replaces exact matching with:

1. **Normalisation** - slang/contractions expanded (``u`` -> you,
   ``wanna`` -> want to), filler stripped (so, like, basically, please),
   punctuation removed for matching (kept separately for maths/slots).
2. **Intent classification by example** - each intent has varied example
   utterances written as a person might actually say them. An incoming
   utterance is scored against every example (Dice coefficient over
   content tokens, with light fuzzy token matching for typos). The best
   intent wins if it clears a confidence threshold.
3. **Slot extraction** - the thing after the verb: app names for
   open/close, the text for write-in-notepad, numbers for train, the
   arithmetic expression for calculator, your name, what to remember.
4. **Learning from corrections** - ``teach <phrase> means <intent>``
   stores that phrase as a new example (in Mira's memory DB). Similar
   phrasings then classify correctly. This is deliberately small, honest
   supervised learning over the user's own wording - not an LLM, and it
   does not pretend to understand topics outside the intent set.

Honest scope: this understands *commands and common conversation* about
Mira's actual abilities. It cannot answer arbitrary questions, reason
about new topics, or hold open-ended conversation; the fallback says so.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

# --------------------------------------------------------------------------
# normalisation
# --------------------------------------------------------------------------

_SLANG = {
    "u": "you", "ur": "your", "ya": "you", "pls": "please", "plz": "please",
    "thx": "thanks", "wanna": "want to", "gonna": "going to",
    "gotta": "have to", "gimme": "give me", "lemme": "let me",
    "kinda": "kind of", "sorta": "sort of", "yeah": "yes", "yep": "yes",
    "nope": "no", "ok": "okay", "hiya": "hello", "hey": "hello",
    "hii": "hello",
}
_CONTRACTIONS = {
    "i'm": "i am", "don't": "do not", "can't": "cannot", "won't": "will not",
    "what's": "what is", "it's": "it is", "you're": "you are",
    "i've": "i have", "i'll": "i will", "that's": "that is",
}
_FILLER = {"so", "well", "like", "basically", "actually", "just", "um",
           "uh", "er", "please", "okay", "right", "listen", "hey",
           "really", "very", "now", "then"}
_STOP = {"i", "you", "me", "my", "your", "the", "a", "an", "to", "for",
         "of", "it", "is", "are", "am", "do", "does", "did", "can",
         "could", "would", "will", "please", "want", "wants", "need",
         "needs", "let", "know", "tell", "give", "show", "get", "got",
         "have", "has", "had", "what", "when", "where", "who", "how",
         "this", "that", "there", "here", "with", "in", "on", "at",
         "some", "any", "all", "up", "out", "now", "then", "about"}


def normalize(text):
    """Lowercased, slang-expanded, punctuation-free token list."""
    t = text.lower()
    for k, v in _CONTRACTIONS.items():
        t = t.replace(k, v)
    t = re.sub(r"[^a-z0-9+\-*/(). ]", " ", t)
    tokens = []
    for tok in t.split():
        for part in _SLANG.get(tok, tok).split():
            tokens.append(part)
    tokens = [tok for tok in tokens if tok not in ("",)]
    # vocative: "open spotify mira" / "hey mira" - her name as address,
    # not content (keep it only if it is the whole utterance)
    if len(tokens) > 1:
        tokens = [tok for tok in tokens if tok != "mira"]
    return tokens


def content_tokens(text):
    """Tokens minus filler only.

    Stopwords are deliberately KEPT: in short commands the question words
    and pronouns ARE the signal ("what can you do" vs "how are you" vs
    "what am i doing" differ only in words a stopword list would delete -
    Test 5's first smoke test proved exactly that)."""
    toks = normalize(text) if isinstance(text, str) else list(text)
    return [t for t in toks if t not in _FILLER] or toks


def _token_match(a, b):
    if a == b:
        return True
    # light typo tolerance for longer words
    if len(a) >= 5 and len(b) >= 4 and abs(len(a) - len(b)) <= 1:
        return SequenceMatcher(None, a, b).ratio() >= 0.8
    return False


def _dice(tokens_a, tokens_b):
    if not tokens_a or not tokens_b:
        return 0.0
    used = set()
    hits = 0
    for a in tokens_a:
        for j, b in enumerate(tokens_b):
            if j not in used and _token_match(a, b):
                used.add(j)
                hits += 1
                break
    return 2 * hits / (len(tokens_a) + len(tokens_b))


# --------------------------------------------------------------------------
# intents + example utterances (as people actually phrase them)
# --------------------------------------------------------------------------

INTENTS = {
    "greeting": [
        "hello", "hi there", "hey mira", "good morning", "good evening",
        "hola mira", "hello how are you", "hi how is it going",
    ],
    "capabilities": [
        "what can you do", "what can you do for me", "show me your abilities",
        "what are your features", "help me understand what you can do",
        "what do you do", "list your commands", "what are you capable of",
        "tell me what you can do", "what can u do", "so what can you do",
        "what can help you do", "your abilities", "how can you help me",
    ],
    "identity": [
        "who are you", "what is your name", "introduce yourself",
        "tell me about yourself", "are you an ai", "what are you",
    ],
    "wellbeing": [
        "how are you", "how are you doing", "how is it going",
        "how do you feel", "are you okay", "how are things",
    ],
    "thanks": ["thank you", "thanks", "thanks a lot", "thank you so much"],
    "bye": ["bye", "goodbye", "good night", "see you later", "got to go"],
    "time": ["what time is it", "current time", "tell me the time",
             "what is the time right now"],
    "date": ["what is the date", "what day is it today", "tell me today date",
             "what is today"],
    "joke": ["tell me a joke", "make me laugh", "a funny joke please",
             "say something funny"],
    "calculator": [
        "calculate 15 + 27", "what is 100 divided by 4", "compute 9 * 9",
        "12 * 9", "add 5 and 7", "math question here",
    ],
    "open_app": [
        "open spotify", "launch calculator", "start paint", "run explorer",
        "open the calculator", "open up spotify please", "start chrome",
        "fire up paint", "open vscode", "bring up calculator",
        "open my music app", "launch the browser",
    ],
    "close_app": [
        "close spotify", "quit calculator", "shutdown paint",
        "close the calculator", "stop spotify", "exit paint",
    ],
    "write_notepad": [
        "write hello world in notepad", "type a note in notepad",
        "put this in notepad", "note this down in notepad",
        "write in notepad that the meeting is at five",
    ],
    "train": [
        "train yourself", "train for 120 episodes", "learn from the app",
        "start training", "practice on the simulated app",
        "train 60 times", "teach yourself how the app works",
    ],
    "status": [
        "status", "your status", "how much ram are you using",
        "are you running okay", "show your status", "memory usage",
    ],
    "learned": [
        "what have you learned", "what did you learn", "show your skills",
        "what do you know how to do", "your learned features",
        "what have you experienced", "list your skills",
    ],
    "probe": [
        "probe the new app", "explore app b", "poke the unfamiliar app",
        "test the unknown application", "investigate app b",
    ],
    "name_recall": [
        "what is my name", "do you know my name", "who am i",
        "tell me my name",
    ],
    "app_list": [
        "what apps can you open", "list installed apps", "which apps do you know",
        "show available applications", "what programs are installed",
    ],
    "refresh_apps": [
        "refresh apps", "rescan applications", "find new apps",
        "update your app list", "rediscover installed programs",
    ],
    "space_query": [
        "what am i doing", "what am i working on", "look at my screen",
        "describe my workspace", "what is on my desktop right now",
        "what am i doing right now", "see what i am doing",
        "what is happening on my computer", "summarize my space",
        "what app am i in", "look around and tell me",
    ],
    "find_file": [
        "find my notes", "where are my project files", "locate my resume",
        "find the file about budgets", "search my folders for invoices",
        "where did i keep my photos", "find my documents",
    ],
    "play_music": [
        "play some music", "i want music", "put on some songs",
        "play tunes", "music please", "open spotify and play music",
    ],
    "feeling_chat": [
        "i am bored", "i am tired", "i feel sad", "i am happy today",
        "i am stressed", "feeling lonely", "i am excited",
        "what should i do i am bored", "i am sleepy",
    ],
    "friend_chat": [
        "talk to me", "let us chat", "i want to talk", "keep me company",
        "tell me something interesting", "chat with me for a while",
        "i am bored talk to me", "say something to cheer me up",
    ],
}
INTENT_KEYS = sorted(INTENTS)


class Understanding:
    """Classifier over base examples + user-taught examples."""

    def __init__(self, taught_examples=None):
        # taught_examples: iterable of (phrase, intent)
        self._examples = {k: list(v) for k, v in INTENTS.items()}
        self._taught = []
        for phrase, intent in taught_examples or []:
            if intent in self._examples:
                self._examples[intent].append(phrase)
                self._taught.append((phrase, intent))
        self._cache = {}
        for intent, phrases in self._examples.items():
            for p in phrases:
                self._cache.setdefault(intent, []).append(content_tokens(p))

    def teach(self, phrase, intent):
        if intent not in self._examples:
            return False
        self._examples[intent].append(phrase)
        self._cache[intent].append(content_tokens(phrase))
        self._taught.append((phrase, intent))
        return True

    def taught_count(self):
        return len(self._taught)

    def classify(self, text):
        """(intent, confidence, scores) - intent None if below threshold."""
        toks = content_tokens(text)
        if not toks:
            # e.g. "hello" is entirely stop-ish after filtering? keep raw
            toks = normalize(text)
        scores = {}
        for intent, example_toks in self._cache.items():
            scores[intent] = max((_dice(toks, et) for et in example_toks),
                                 default=0.0)
        # keyword backstops for short command forms ("open spotify" has
        # only ONE content token after stopword removal, so Dice against
        # two-token examples is capped; the verb is decisive there)
        norm = normalize(text)

        def has(*words):
            return any(w in norm for w in words)

        if norm and norm[0] in ("open", "launch", "start", "run", "fire") \
                and len(norm) >= 2:
            scores["open_app"] = max(scores.get("open_app", 0), 0.9)
        if norm and norm[0] in ("close", "quit", "exit", "shutdown") \
                and len(norm) >= 2:
            scores["close_app"] = max(scores.get("close_app", 0), 0.9)
        _open_close_first = bool(norm) and norm[0] in (
            "open", "launch", "start", "run", "fire", "close", "quit", "exit")
        if not _open_close_first and (
                has("calculator", "calculate", "compute") or
                re.search(r"\d+\s*[-+*/%]\s*\d+", text)):
            scores["calculator"] = max(scores.get("calculator", 0), 0.9)
        if has("joke", "funny"):
            scores["joke"] = max(scores.get("joke", 0), 0.85)
        best = max(scores.items(), key=lambda kv: kv[1]) if scores else (None, 0.0)
        intent, conf = best
        if conf < 0.45:
            return None, conf, scores
        return intent, conf, scores


# --------------------------------------------------------------------------
# slot extraction (operates on the ORIGINAL text to keep casing)
# --------------------------------------------------------------------------

_ARTICLES = {"the", "a", "an", "my", "please", "app", "application",
             "program", "up", "for", "me"}
_OPEN_VERBS = {"open", "launch", "start", "run", "fire", "bring"}
_CLOSE_VERBS = {"close", "quit", "exit", "shutdown", "stop", "kill"}


def extract_app_name(text):
    """'open up the Spotify app please' -> 'Spotify'."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9 .+_-]*", text)
    toks = words[0].split() if words else []
    low = [t.lower() for t in toks]
    idx = None
    for i, w in enumerate(low):
        if w in _OPEN_VERBS or w in _CLOSE_VERBS:
            idx = i
            break
    if idx is None:
        return None
    rest = [t for t in toks[idx + 1:]
            if t.lower() not in _ARTICLES and t.lower() != "mira"]
    if not rest:
        return None
    # keep original casing of the remaining phrase
    return " ".join(rest).strip(" .!?")


def extract_write_text(text):
    """'write Hello World in notepad' -> 'Hello World'; None if not that form."""
    m = re.match(r"(?i)(?:write|type|put|note)\s+(.+?)\s+in\s+(?:the\s+)?notepad\s*$",
                 text.strip()) or \
        re.match(r"(?i)notepad\s+(?:write|type)\s+(.+)$", text.strip())
    return m.group(1).strip() if m else None


def extract_math_expr(text):
    m = re.search(r"[0-9][0-9+\-*/(). %]*[0-9)]", text)
    if not m:
        return None
    expr = m.group(0)
    if re.search(r"\d\s*[-+*/%]\s*\d", expr):
        return expr.strip()
    return None


def extract_name(text):
    m = re.search(r"(?i)(?:my name is|i am called|call me)\s+([A-Za-z][A-Za-z ]*)$",
                  text.strip())
    return m.group(1).strip().title() if m else None


def extract_train_episodes(text, default=60):
    nums = re.findall(r"\d+", text)
    if not nums:
        return default
    return max(10, min(300, int(nums[0])))


def extract_remember_text(text):
    m = re.match(r"(?i)(?:remember|note|save|memorize)\s+(?:that\s+)?(.+)$",
                 text.strip())
    return m.group(1).strip() if m else None
