# Mira — Test 4

The AI from `Local_Continually_Learning_AI_Complete_Specification`, fourth
prototype, named **Mira**. Stdlib-only Python, no network, no cloud, no
model downloads. Built and verified on this machine (Windows 11 Home,
8 GB RAM, Python 3.14).

Tests 1–3 proved: a predictive learner can transfer across renamed
simulated apps, memory/audit/enforcer plumbing works, and the code loop
can *check*. Test 4 takes the next steps those versions listed as future
work (Test 1 "Next experiments", Test 2 "Suggested next steps", Test 3
"Not yet built"):

| Gap in Tests 1–3 | Test 4 |
|---|---|
| Colour/labels ignored by hand-coded rule | **Learns which clues matter**: greedy conditional information gain + held-out pruning selects context features from experience |
| Deterministic outcomes; one fluke could become a rule | **Probabilistic** outcome counts with recency decay; a 15% transient "flake" is learned as usually-succeeds |
| No delayed effects | **Delayed-effect attribution**: an async save whose effect appears 2 steps later is credited to the originating action; the planner learns to wait |
| Transfer only via hand-made abstraction, app→app sim only | Transfer measured against exact-memoriser and action-only baselines, **plus a real-filesystem sandbox** (new file names, verified on disk) |
| No real application operated | **Real Notepad driver** (Win32 via `ctypes`): launches, types, saves, verifies by reading the file back — gated by `computer_operate` |
| Code loop could check but not fix | **Closed-loop repair**: taught/verified repair patterns applied in an isolated copy, kept only if the full test suite passes, rolled back otherwise |
| Hard-coded enforcer port | Ephemeral port via portfile; new `computer_operate` permission category |

## Run it

```bat
run_experiments.bat                 :: A-J below (sim + files + code loop)
run_experiments.bat --real-notepad :: + drives real Notepad (takes focus briefly)
run_mira.bat                        :: console: talk normally, or train/probe/status...
run_mira_voice.bat                  :: same, with spoken replies (--voice)
run_panel.bat                       :: Control Panel GUI (CLI: python -m mira.control_panel show)
run_enforcer.bat                    :: enforcement service (needed for gated ops)
python -m mira.main --ui            :: floating window
python -m unittest discover -s tests -v    :: 22 tests (incl. conversation + voice-off)
```

For gated operations (saving the model, code loop, Notepad) the enforcer
must be running (`run_enforcer.bat`, or it is started in-process by the
experiments/tests). Without it Mira denies — fail-closed. `computer_operate`
and `process_execute` are off by default and need approval in the Control
Panel (`allow` + `approve`).

Console quick start — Mira talks, she doesn't need exact commands:

```
hello                       -> Hello. I'm Mira. Type 'help'...
help                        -> everything she understands
my name is Priya            -> Nice to meet you, Priya. (remembered)
what is my name             -> You're Priya - you told me earlier.
open notepad                -> opens real Notepad (needs the enforcer gate, below)
write shopping list  in notepad
close notepad
train 120                   -> learns app A, reports transfer to unseen B
what have you learned       -> trusted clues + what she's experienced
what is 12 * 9              -> 108
goal don't open games during study time
i'm opening a game          -> You planned: ... Is this an exception?
voice on | voice test       -> spoken replies (best installed Windows voice)
filetask                    :: console-only: real-files sandbox demo
```

Conversation is an **intent router, not a language model** (spec 5.5):
greetings, name memory, help, time/date, simple arithmetic, jokes,
status/what-she-learned, training, and the Notepad commands above. For
anything else she says so plainly ("I don't know how to do that yet…")
and logs the input to the audit trail — she does not fake understanding.
Speech output uses the best installed Windows voice (Zira preferred on
this machine; `MIRA_VOICE_NAME` overrides) in a background worker, one
short reply at a time; there is no microphone input in Test 4.

## Measured results (`python -m mira.experiments --real-notepad`)

Frozen evaluation throughout (the learner records nothing while tested):

```
idle RSS at start: 21.4 MB (target <= 100 MB)
A before experience (app A)                  success=0.00 (0/30)  steps=14.0 errors=4.0
A after experience (app A)                   success=1.00 (30/30) steps=4.0  errors=1.3
G features selected from experience: ['dialog_open', 'has_text', 'pending_save']
    gain[dialog_open]=0.430  gain[pending_save]=0.428  gain[has_text]=0.407
    gain[saved]=0.128  gain[colour]=0.068  gain[checked]=0.033
    gain[is_primary]=gain[label]=gain[verb]=gain[wtype]=0.000   (given the action)
C transfer train A -> test B (learned clues) success=1.00 (30/30) steps=3.3 errors=0.7
C baseline exact memoriser (all clues) A->B  success=0.33 (10/30) steps=10.7 errors=2.0
C baseline action-only (no context) A->B     success=0.33 (10/30) steps=12.7 errors=4.7
B retention after restart (B)                success=1.00 (30/30)
F delayed model: lag=2  predicted delta={saved:True, pending_save:False} conf=1.00 support=78
F save_draft goal on B (async save)          success=1.00 (30/30) steps=3.0 errors=1.0
D changed rules C, before retrain            success=0.33 (10/30)
D changed rules C, after retrain             success=1.00 (30/30) steps=3.7 errors=0.0
D re-test old app A (forgetting check)       success=1.00 (30/30) steps=4.0   (see limits)
H real-file sandbox transfer A->B (verified on disk): 10/10
J code loop on unseen proj2: fixed_applied_and_verified, tests pass after
J code loop on different bug (same test): patch_refused (find-text absent), original untouched
I real Notepad: verified=True — file on disk = exactly the text Mira typed
E idle RSS after all work: ~21-29 MB across runs (target <= 100 MB)
```

How to read G honestly: gains are *given the action*, and the action
signature (`click|button|primary`) already encodes verb/widget-type/
is-primary — that part is the perception layer's abstract identity (as in
Test 3), not learned. What is learned is which *state* clues matter.
`label` and `app` gain 0.000 given the action; `colour` shows a small
spurious marginal gain (0.068, finite-sample entropy bias — it is
randomised per episode and cannot predict anything) and is dropped by the
conditional-gain + held-out pruning. The exact-memoriser baseline
conditions on every clue including colour/label/app and collapses to 0.33
on B — that gap is the clue-selection effect, measured not asserted.

## Honest limits (read these)

- **Simulated apps are still simulated.** They are nastier now (stochastic
  flake, delayed async save, randomised irrelevant colour, swapped-rule
  variant C), but there is still no screen perception of a real unfamiliar
  GUI. Real-app operation exists only for Notepad (below) and the
  filesystem sandbox.
- **Notepad uses the shared desktop.** It foregrounds its window and types
  for a few seconds (previous foreground window is restored). Spec §4.1's
  independent workspace is *not* solved — that needs a VM or second
  Windows session. Typing uses `VkKeyScanW`, so it is keyboard-layout and
  ASCII-oriented; the read-back verification reports mismatch instead of
  claiming success when typing goes wrong.
- **FileSandbox actions are abstract verbs** (`rename_tmp`, `write_greet`)
  over a real directory — real files, real verification, but not GUI
  file-manager operation.
- **Code repair is pattern-based, not autonomous debugging.** A fix exists
  only if the user taught it (`teach-fix`) or the same signature was
  previously verified. Signatures are (failing test, exercised function);
  patches must match exactly once. Unknown failures are refused, not
  guessed at. Mira never edits its own code in Test 4 (`self_modify`
  category exists, default off; controlled self-modification is Stage 9).
- **D re-test of A = 1.00 needs care:** evaluation freezes the learner but
  the agent still explores/replans and bans deterministic failures within
  the episode, so it can recover in-episode after the rules changed.
  That is recovery, not proof that old knowledge was retained at model
  level (recency decay deliberately lets new evidence win).
- **Enforcer is still same-OS-user.** Separate process + fail-closed +
  panel-only policy writes, but a determined process running as you could
  still edit `policy.json`. The real boundary needs separate Windows
  accounts/ACLs or a service (Test 3 README, steps 1–2).
- **Voice is now speech output only** (installed Windows voices — classic
  SAPI, not neural; no microphone input; Test 2's optional Vosk path is
  not carried over). Conversation is a pattern/intent router, not an LLM:
  broad small-talk and open reasoning are beyond it, by design (§5.5 —
  an LLM would be a later on-demand specialist, loaded only if needed).
  No microphone/screen observation is enabled anywhere.
- **Experience is capped** (last 8000 transitions kept, recency-weighted);
  there is no compression or consolidation of the transition store itself
  yet — `Memory.consolidate()` only merges/retires facts and dead repairs.

## Layout

```
mira/learner.py     clue selection (conditional gain + held-out pruning),
                    probabilistic recency-weighted model, delayed effects
mira/agent.py       BFS planner over learned model + explorer, failure bans
mira/environments.py SimulatedApp2 (flake/delayed/colour), FileSandbox (real FS)
mira/memory.py      SQLite facts/goals/episodes/repairs + hash-chained audit
mira/enforcer.py    policy check (fail-closed); enforcer_server.py process
mira/control_panel.py  ONLY writer of policy.json (CLI + Tk GUI)
mira/code_loop.py   diagnose -> match repair -> patch copy -> verify/rollback
mira/notepad_driver.py real Notepad via Win32 ctypes, read-back verification
mira/core.py        Mira: conversation intent router, train/probe, gated operations
mira/voice.py       spoken replies (installed Windows voice, background worker)
mira/experiments.py experiments A-J        tests/ 15 unittests
examples/demo_project/  deliberately buggy calc.py for the code loop
data/               created at runtime: memory.db, model.json, policy.json
```

## Suggested next steps

1. Perception of a real unfamiliar app via UI Automation in a VM/second
   session (Stage 4–5 properly), replacing the shared-desktop Notepad hack.
2. Learn repair *generation* from verified episodes (propose patches for
   signatures with evidence, test in copies) instead of only taught ones.
3. Transition-store compression/consolidation so memory growth is bounded
   by knowledge, not episode count.
4. OS-account separation for the enforcer (the real §12 boundary).
