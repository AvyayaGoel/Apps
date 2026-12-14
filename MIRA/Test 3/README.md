# Local, Continually Learning AI — Prototype (Stages 0–3)

A stdlib-only Python prototype of the system in
`Local_Continually_Learning_AI_Complete_Specification`. No dependencies,
no network use, no cloud. Built and verified on this machine
(Windows 11 Home, 8 GB RAM).

## Run it

```bat
run_experiments.bat        :: the learning experiments (numbers below)
run_ai.bat                 :: interactive console
run_panel.bat              :: Control Panel GUI (separate from the AI)
python -m unittest discover -s tests -v
```

Console basics: `train 150`, `status`, `remember <note>`, `goal <text>`,
`check <app>`, `code-loop <dir>`, `pause`/`resume`, `quit`.
Floating window: `python -m local_ai.main --ui`

For gated actions to work (saving the learned model, running the code
loop), start the enforcer from the Control Panel, then allow
`process_execute` there if you want the code loop to run tests.

## What is actually implemented

| Spec area | Implementation |
|---|---|
| Tiny persistent core (§3, §14A) | `local_ai/core.py` — event-driven, no polling loops |
| Memory (§6) | `local_ai/memory.py` — SQLite on disk; facts with kind/confidence/provenance; goals; episodes; consolidation |
| Audit (§13.3) | hash-chained append-only log; tampering is detected (`verify_audit`) |
| Learning (§5) | `local_ai/learner.py` — predictive (context, action) → outcome model with hierarchical contexts (exact / abstract / coarse) and recency decay |
| Planning + failure recovery (§5.1, §5.3) | `local_ai/planner.py` — BFS over *predicted* transitions; failed actions are banned for the episode, never blindly repeated |
| Experiments (§18) | `local_ai/experiments.py` — reproducible A–E with baselines |
| Control Panel + enforcer (§12) | `local_ai/control_panel.py` (only writer of `policy.json`), `local_ai/enforcer.py` + `enforcer_server.py` (separate process, fail-closed) |
| Goals / concise replies (§7, §10) | `core.handle_message` — e.g. goal "don't open games during study time" + "I'm opening a game" → "You planned: … Is this an exception?" |
| Floating UI (§12) | `local_ai/floating_ui.py` — bottom-right Tk window, status + pause |
| Coding loop (§8.2, skeleton) | `local_ai/code_loop.py` — inspect → gated test run → verify → record. It does not yet edit/fix code by itself |

## Measured results (`python -m local_ai.experiments`, seed 7, 150 train episodes)

```
A before experience (app A)            success=0.33 steps=6.9 errors=75
A after experience (app A)             success=1.00 steps=3.0 errors=0
C transfer  train A -> test B          success=1.00 steps=3.0 errors=0
C baseline  exact memoriser A -> B     success=0.37 steps=6.7 errors=67
C baseline  random, no learning (B)    success=0.20 steps=7.3 errors=76
B retention after restart (B)          success=1.00 steps=3.0 errors=0
changed rules, before retrain          success=0.77 errors=71 recovered=23
changed rules, after retrain           success=1.00 steps=3.0 errors=0
Experiment E: idle RSS ~14 MB bare / ~21 MB with modules loaded (target < 100 MB)
```

How to read this honestly: apps A and B are *simulated* GUIs with the same
abstract rules but different names, labels and widget ids. The learner
transfers because its abstract contexts (widget type, is-primary, state
flags) drop app/label identity; the exact-memorisation baseline cannot.
That demonstrates the spec's core distinction (§5.2) in a controlled
setting — it is not evidence about real applications yet. Two real bugs
were found and fixed by these tests: evaluation leakage (learning during
held-out tests) and planner "model exploitation" (BFS looping on phantom
coarse-backoff predictions).

## Making it "part of the system" — speed and reach, honestly

Being in the kernel would not make this fast, and your spec (§12.2) is
right to forbid the AI from owning its control boundary. The realistic
path on Windows, in order:

1. **Native service core (speed).** Re-implement the small core in C# or
   Rust as a Windows Service. Prediction lookup is a hash-map read
   (microseconds) and BFS planning over a few dozen abstract actions is
   milliseconds either way; native code mainly cuts footprint
   (Python ≈14 MB vs a native daemon ≈2–5 MB) and removes interpreter
   overhead. The real latency bottlenecks will be the target apps
   themselves and any screenshot/vision steps — not the core.
2. **Separate accounts (the real §12 boundary).** Enforcer/policy under
   one service account, the AI under a restricted account with ACLs:
   it cannot write `policy.json`, cannot stop the enforcer service, and
   its file access is limited to granted roots. Today everything runs
   as your user, so the enforcer is an architectural boundary only —
   this step is what makes it an OS boundary. (Needs a one-time
   elevated setup by you.)
3. **Its own session/workspace (reach without stealing your input).**
   An agent helper in a separate Windows session (or a VirtualBox/QEMU
   VM — this machine is Windows 11 *Home*, so no Hyper-V) perceives via
   UI Automation (structured, cheap) plus screenshots on demand, and
   acts via UIA Invoke/SetValue first, `SendInput` only inside its own
   session. A virtual desktop alone is not isolation (§4.1).
4. **On-demand specialists (slow path).** Optional local LLM/vision
   models loaded only for novel language/visual tasks and unloaded
   after (§3.3, §3.4). The fast path never waits for them.
5. **Kernel/driver: not recommended.** A virtual-HID driver needs a
   signed driver and one bug takes down the whole machine; it buys
   nothing for this workload. If ever needed, it would be a tiny,
   separate input driver — the enforcer stays a user-mode service.

"Handles the whole system" then means: a read-only observer service
(UIA/ETW events) can *report* system-wide state, while every *action*
still goes propose → enforcer check → execute, at the point of operation.

## Not yet built (later roadmap stages)

Real GUI operation in an isolated session (Stage 4–5), autonomous code
editing/fixing on top of the verified loop (Stage 6), voice (Stage 8),
controlled self-modification experiments (Stage 9), and the OS-account
boundary above. Perception noise and goal-dependent outcomes in real
apps are the open research problems (§19), not solved here.

## Layout

```
local_ai/   core, learner, planner, environments, memory,
            enforcer(+server), control_panel, floating_ui,
            code_loop, experiments, resource_monitor
tests/      unittest suite (10 tests)
examples/   demo_project for the code loop
data/       created at runtime: memory.db, model.json, policy.json
```
