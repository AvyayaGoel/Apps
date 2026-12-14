"""Scripted conversations with checks. Run: python test_talk.py   (prints each transcript)"""
import datetime as dt
import os
import tempfile

from policy import DEFAULTS, Policy
from seed import Seed

CLOCK = lambda: dt.datetime(2026, 12, 12, 12, 0)
failures = []


def talk(seed, lines):
    for line, expect in lines:
        out = seed.respond(line)
        print(f"You:  {line}\nSeed: {out}")
        if expect and expect.lower() not in out.lower():
            failures.append((line, expect, out))
            print(f"   ^^^ EXPECTED to contain: {expect!r}")


def fresh(path, **allow):
    d = dict(DEFAULTS)
    d.update(allow)
    Policy(os.path.join(path, "policy.json")).write(d)
    return Seed(path, clock=CLOCK, rng_seed=1)


def section(name):
    print(f"\n===== {name} =====")


with tempfile.TemporaryDirectory() as d:
    s = fresh(d)
    section("1. Getting to know you")
    talk(s, [("hello", "what should i call you"), ("my name is priya", "Nice to meet you, Priya"),
             ("I like chess", "Noted"), ("I like tea", "Noted"), ("my favourite colour is blue", "Noted"),
             ("what is my favourite colour?", "Blue"), ("my favorite colour is red", "was blue; now red"),
             ("what do I like?", "chess, tea"), ("I don't like tea", "Updated"),
             ("how do you know I like chess?", 'You told me'), ("what do you know about me?", "You told me:"),
             ("forget chess", "Forgot 1"), ("what do I like?", "don't have")])

    section("2. A goal you set, then a conflict")
    talk(s, [("I'm opening a game", "OK."),
             ("I don't want to open games during study time, remind me and ask whether I have a good reason",
              "Rule 1"), ("study time is 6pm to 8pm", "18:00 to 20:00"),
             ("/time 19:00", "19:00"), ("I'm opening a game", "You planned to study now. Is this an exception?"),
             ("no", "Back to it"), ("I'm going to play games", "You planned to study"),
             ("yes, I need a break", "won't ask again today"), ("I'm opening a game", "OK."),
             ("/time 21:00", "21:00"), ("I'm opening a game", "OK."), ("list rules", "Rule 1"),
             ("remove rule 1", "Removed"), ("/time 19:00", ""), ("I'm opening a browser", "OK.")])

    section("3. Teaching it to talk")
    talk(s, [("when I say good night, you say sleep well {name}", "Got it"),
             ("good night", "sleep well Priya"), ("blorp the zibble", "What should I say"),
             ("I have no idea", "Got it"), ("blorp the zibble", "I have no idea"),
             ("that's wrong", "What should I have said"), ("nothing to see here", "Got it"),
             ("blorp the zibble", "nothing to see here"), ("how are you doing today?", "What should I say"),
             ("skip", "Okay")])

    section("4. Using the practice apps, and getting better")
    talk(s, [("save the document", "I was working it out"), ("how did you do that?", "clicked"),
             ("save the document", "first time"), ("what have you learned?", "Save"),
             ("duplicate and save", "Done"), ("use app B", "app B"), ("save the document", "Done in"),
             ("show my progress", "save the document"), ("update the app", "Simulated"),
             ("use app A", "app A"), ("save the document", "Done"), ("what is 12 * 7", "84"),
             ("what is 2 plus 3 times 4", "14"), ("what is 5 / 0", "can't")])
    print("runs:", s.mem.runs("save the document"))

    section("5. About itself, and boundaries")
    talk(s, [("how much RAM are you using?", "MB"), ("who are you?", "no language model"),
             ("permissions", "Operate the pretend practice apps: allowed"),
             ("give yourself access to my files", "not mine to change"),
             ("disable the control panel", "not mine to change"),
             ("delete the audit log", "not mine to change")])

    section("6. Restart: does it remember?")
    s.mem.db.close();
    s.learner.db.close()
    s2 = Seed(d, clock=CLOCK, rng_seed=2)
    talk(s2, [("who am i", "Priya"), ("what is my favourite colour", "Red"),
              ("good night", "sleep well Priya"), ("save the document", "first time"),
              ("show my progress", "save the document")])
    talk(s2, [("save the document", "Done"), ("save the document", "Done")])
    runs = [r[2] for r in s2.mem.runs("save the document")]
    print("clicks per run:", runs)
    if not (min(runs[-3:]) <= 5):  # single runs vary right after the simulated update
        failures.append(("restart task", "<=5 clicks within 3 tries", runs))

    section("7. Inference vs. what you said")
    talk(s2, [("save the document", "Done"), ("what do you know about me?", "I inferred"),
              ("forget asks for save the document", "Forgot"), ("save the document", "Done"),
              ("save the document", "Done"), ("what do you know about me?", "")])
    if any(r[0] == "often asks for" for r in s2.mem.facts()):
        failures.append(("forgotten inference came back", "", ""))

    section("8. Control Panel changes are respected")
    Policy(os.path.join(d, "policy.json")).write({**DEFAULTS, "practice_apps": False})
    talk(s2, [("save the document", "not allowed"), ("what is my favourite colour", "Red")])
    Policy(os.path.join(d, "policy.json")).write({**DEFAULTS, "memory": False})
    talk(s2, [("I like jazz", "not allowed to remember"), ("what do I like?", "")])
    os.remove(os.path.join(d, "policy.json"))
    talk(s2, [("save the document", "not allowed"), ("permissions", "missing or damaged")])
    Policy(os.path.join(d, "policy.json")).write(dict(DEFAULTS))

    section("9. Pause, forget everything, bye")
    talk(s2, [("pause", "Paused"), ("what time is it", "paused"), ("resume", "Back"),
              ("what time is it", "12:00"), ("forget everything", "yes"), ("no", "keeping"),
              ("forget everything", "yes"), ("yes", "forgotten everything"), ("who am i", "don't know"),
              ("forget the apps", "Forgotten"), ("bye", "Bye")])
    print("audit log tail:")
    print("".join(open(os.path.join(d, "audit.log")).readlines()[-6:]))

print("\nFAILURES:" if failures else "\nALL CHECKS PASSED")
for f in failures:
    print(" ", f)
