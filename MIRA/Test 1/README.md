# Seed AI - first learning experiment

Needs Python 3.8 or newer. Nothing to install, no internet, no model.

    python experiments.py   # reproduce the results below
    python play.py          # give it tasks and watch it click; delete memory.db to make it forget

## How it works
It sees a pretend app as seven buttons (icon, word, colour) and six yes/no facts about the screen.
It is never told what a button does. It clicks, compares before and after, and records
what changed and what had to be true. It plans with those learned rules, and experiments when
it has none. For an unfamiliar button it guesses from the icon or word.

## Results
```
Success within 12 clicks, average of 30 runs

agent                   untrained  practised    new app  updated app
random clicker                27%        28%        21%          29%
macro recorder                35%        37%        28%          35%
learner, no transfer          60%       100%        33%          96%
learner                       60%       100%        84%          96%

App A after two restarts and learning app B: 100%
New app with different icons: 36%
New app with different icons and words: 33%
Peak memory of this whole run: 20 MB
```
"untrained" is above random because the learner keeps learning while it is being tested.

## What this does NOT show
- The apps are simulations with simple, deterministic, yes/no rules. No screen, mouse or real software.
- Transfer works through shared icons and words (see the last two result lines). It is not
  understanding a concept from behaviour alone.
- You defined nothing per app, but I chose what it can observe, and told it to ignore colour.
- Peak memory is for this tiny program only. It says nothing about perception or language.
- All experience is replayed from SQLite at start-up and never compressed, so it grows forever.

## Next experiments
1. Learn which clues to trust (remove the hand-coded colour rule).
2. Transfer by behaviour: probe unfamiliar buttons and match them to known effects.
3. Randomness and delayed effects, so one fluke does not become a rule.
4. One real, harmless app in a virtual machine, read through its accessibility tree.
