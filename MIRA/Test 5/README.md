# Mira — Test 5

The AI from `Local_Continually_Learning_AI_Complete_Specification`, fifth
prototype. Test 4 taught Mira to learn and to operate Notepad; Test 5
teaches her to **understand how you talk, look at your space, and adapt
to you** — like a friend who sits next to you and can see what you're
doing, not a command terminal.

Stdlib-only Python, no network, no cloud. Verified on this machine
(Windows 11 Home, Python 3.14).

## What changed in Test 5

| Test 4 | Test 5 |
|---|---|
| Exact-phrase matching (“what can you do” ✓, “so what can u do” ✗ → “Nothing noted.”) | **NLU layer** (`mira/nlu.py`): slang/filler normalisation, intent classification by example, slot extraction, **teachable from corrections** (“teach X means Y” persists) |
| Only Notepad had a driver | **Generic app discovery + launching** (`mira/apps.py`): scans Start Menu, App Paths, `Get-StartApps`, PATH — **195 apps found on this PC**; “open spotify / calculator / paint / VS Code…” resolves fuzzily (typos, “vs code”), ambiguity and not-found reported honestly |
| Old classic `system32` Notepad | **Modern tabbed Notepad preferred** (Store app, your default `.txt` handler): opens your file as a tab, types, verifies on disk, closes only her own tab — your existing Notepad session is never typed into or closed. Classic is fallback only |
| No awareness of the user | **Space observer** (`mira/space.py`): foreground app/window, open windows, shared-folder summaries, clock/idle — on demand, permission-gated, no polling, no screenshots |
| Static facts | **Dynamic profile** (`mira/profile.py`): patterns inferred from repeated snapshots, always labelled *inferred* with confidence; stated facts are never overridden; “forget …” actually removes evidence |
| Conversation = a few shapes | **Friend layer**: personalised greetings (name, time of day, what you're in), “what am I doing?”, “find my notes”, “play music”, bored/tired/sad replies that use your context, goals/conflict reminders |

## Talk to her

```
hello
so what can u do            -> her capabilities, tailored to discovered apps
my name is Priya            -> remembered (and used in greetings)
what am i doing             -> what she can see (foreground, windows, folders)
what am i working on        -> same, plus inferred patterns from snapshots
open spotify                -> opens any installed app (gated, see below)
play music                  -> opens Spotify/your music app
find my notes               -> searches folders you've shared with her
i am bored                  -> contextual, friendly reply
teach spoti time means time -> she learns YOUR phrasing, permanently
train 120                   -> her learning experiments (unchanged from Test 4)
```

Console extras: `voice on/off/test/list`, `filetask`, `code-fix`,
`teach-fix`, `audit`, `status`, `features`, `probe`.

## Enabling her senses (Control Panel — she can't grant these herself)

Run the enforcer (`run_enforcer.bat`) — or just press **Start enforcer**
in the PyQt6 Control Panel (saved settings do nothing until the service
runs; Mira fails closed and tells you exactly that) — then in the panel:

- `allow screen_observe` — let her see foreground/window titles (“what am I doing?”)
- `allow + approve computer_operate` — let her open apps / drive Notepad
- `addsandbox <folder>` per folder — let her summarise/find files there
  (file_read is per-root; unshared folders are reported as not shared,
  never silently scanned)

Voice: `run_mira_voice.bat` (or type `voice on`). Speech output uses the
best installed Windows voice (Zira here); there is no microphone input.

## Measured here

- **34/34 unit tests pass**, including a 20-phrase paraphrase suite, the
  PyQt6 panel availability check, and the enforcer-down wording
  (slang/filler/typos variants → correct intent + slots), teach-then-reuse
  persistence, fuzzy app matching on a synthetic catalog, space answers
  from a fake observer, profile inference refusing to infer from a
  single sighting, and generic open/close with a fake launcher.
- **195 installed apps discovered** on this PC; “open spotify” resolves
  to the real Spotify app (exact match beats `spotify_cli`).
- **Modern Notepad verified live**: ask “which notepad version are you
  using?” → modern Store app; open → write → read-back verified on disk
  → close (own tab only) → one-shot write also verified.
- **Real space snapshot taken**: foreground window + open windows +
  idle time returned; with gates off she reports exactly what's blocked.
- Sim experiments A–J from Test 4 are unchanged (the learner core is the
  same); Test 5 adds K (paraphrase accuracy + teach-to-learn), L (real
  snapshot + profile inference) and M (optional `--real-apps`) sections
  to `python -m mira.experiments`. Run it for the full numbers.

## Honest limits

- **Understanding is a classifier + rules, not an LLM.** It understands
  commands and conversation *about Mira's abilities*. Arbitrary questions
  and open-ended reasoning are beyond it — she says so and offers to learn
  the phrasing. A language model remains a possible later on-demand
  specialist (spec 5.5/14I), not the core.
- **Space awareness is gated and on-demand.** No background watching, no
  screenshots yet, no keystroke/content inspection. Folder scans are
  shallow (≤2 levels, capped) and only in roots you share.
- **Inference is conservative and labelled.** Patterns need repeated
  snapshots; confidences are evidence shares, not calibrated truth.
  Check her inferences with “what am i doing” — they print as inferences.
- **Generic app control = open/close only** (except Notepad, which she
  can type into and verify). Closing Store apps by window title can miss
  when the title isn't the app name; exe launches she started can be
  closed by pid.
- **Modern Notepad safety**: she types only after verifying the active
  window/tab shows *your* file, and closes only her own tab. If its
  Open-dialog flow (Ctrl+O fallback path) ever fails, she aborts and
  reports instead of typing blindly.
- Enforcer still runs as your OS user (architectural boundary). The real
  §12 boundary needs separate Windows accounts (see Test 3/4 notes).
- Voice is output-only with classic installed voices (not neural);
  microphone input would need a recogniser (Test 2 documented Vosk).

## Layout (new/changed in Test 5)

```
mira/nlu.py        normalisation, intent-by-example classifier, slots, teach()
mira/apps.py       installed-app discovery (cache in data/apps_cache.json),
                   fuzzy matching, generic launch/close
mira/space.py      on-demand observer: foreground/windows/folders/idle, find
mira/profile.py    snapshot->patterns inference; space summaries for speech
mira/notepad_driver.py  modern-first Notepad (default handler / AppID+Ctrl+O),
                   classic fallback, title-verified typing, tab-safe cleanup
mira/memory.py     + nlu_examples (taught phrasings), snapshots (bounded 1000)
mira/core.py       NLU dispatch conversation, space queries, generic apps,
                   teach-from-chat, friend replies; learner/enforcer as Test 4
mira/control_panel.py  PyQt6 panel (needs `pip install PyQt6`; Tk fallback):
                   permissions, folder roots, audit tab, Start/Stop enforcer
tests/             34 tests (NLU suite, apps, space/profile, conversation…)

Speed notes (Test 5.1): greetings use a foreground-only light context
(no folder scans); the first app lookup uses fast sources
(registry/PATH/shortcuts) and only runs the slow full Store-app scan on
a miss or `refresh apps`; her name as a vocative ("open spotify mira")
is stripped before slot extraction. A cold "
hello + open spotify mira" exchange measured ~0.5 s total here.
```
