# Seed - a talking prototype of the spec AI

Runs entirely on your computer. No API, no internet, no language model, nothing to install
(Python 3.8+ only). You type, Seed answers on screen and out loud using the voice already built
into your operating system.

    python chat.py                # type and hear replies
    python chat.py --no-voice     # silent
    python control_panel.py show  # what Seed is allowed to do
    python test_talk.py           # scripted conversations with checks
    python experiments.py         # the learning experiment from the first prototype

Type /help in the chat for everything it understands. A good first minute:

    my name is Priya
    I like chess
    study time is 6pm to 8pm
    I don't want to open games during study time, remind me and ask if I have a good reason
    /time 19:00
    I'm opening a game                  -> "You planned to study now. Is this an exception?"
    when I say good night, you say sleep well {name}
    save the document                   (run it 5 times: 7, 7, 4, 4, 3 clicks)
    what have you learned?   /   how do you know I like chess?   /   what do you know about me?

## What is built, against your spec
| Spec | In this prototype |
|---|---|
| Local, no cloud | Yes. The program has no network code at all. |
| Under 100 MB idle | About 18-20 MB measured (the Python process only, not the voice engine). |
| Concise replies | Yes. Longer lists are only printed, and only the first line is spoken. |
| Persistent memory, provenance, uncertainty | SQLite. Each fact keeps your exact words and date. "stated" is kept apart from "inferred" (with a confidence), and inference never overrides what you said. |
| Goals and exceptions | Rules like the study example. It asks once, remembers an exception for the day, and you can list or remove rules. |
| User controls and can inspect | "what do you know about me", "forget X", "forget everything", "pause". |
| Learns by experience | It learns what buttons do in two pretend apps by clicking and watching what changes (nobody tells it). It keeps that across restarts. |
| Control Panel outside the AI | control_panel.py edits data/policy.json. Seed only reads it, checks it at every action, denies when it is missing or damaged, and refuses requests to change it. It logs to data/audit.log. |
| Microphone visible and controllable | Off by default. Allowed only through the Control Panel. |

## Measured here
Learning curve for one task (40 runs): clicks on tries 1-8 = 7, 7, 4, 4, 3, 3, 3, 3.
Every run reached the 3-click minimum by try 5. After a simulated app update (two buttons swap
meaning) it recovers in about 2 tries.

Share of tasks finished within 12 clicks (30 runs):

    agent                 untrained  practised  new app  updated app
    random clicker           27%        28%       21%       29%
    macro recorder           35%        37%       28%       35%
    learner, no transfer     95%       100%       79%       86%
    learner                  95%       100%       81%       90%

## Honest limits (read these)
- **It is not a conversational AI.** It recognises a fixed set of sentence shapes. Anything else,
  it says it doesn't know and asks what to say. It cannot reason about new topics. You extend it
  by teaching it ("when I say X, you say Y"). Open conversation needs a language model; that was
  your call to leave out, and this is what it costs.
- **It does not operate your real computer.** The "apps" are simulations. No screen reading, no
  mouse, no real software. That is the next stage of your roadmap.
- **The permission boundary is a rehearsal, not security.** Seed and the Control Panel run as the
  same OS user, so a determined program could still edit the file. A real boundary needs a
  separate OS account or service (your spec 12.2-12.3).
- **Voice output** uses PowerShell on Windows, `say` on macOS, `espeak-ng` on Linux. I could not
  test Windows or macOS audio from where I built this, so expect to fix small things there. The
  first spoken reply on Windows can lag about a second.
- **Microphone input is optional and the one place a pretrained model is involved.** It uses Vosk,
  a small offline speech-recognition model (it recognises words, it does not think). It needs:
  `pip install vosk sounddevice`, a model unzipped to `models/<name>/` next to chat.py
  (e.g. vosk-model-small-en-us from alphacephei.com/vosk/models, ~40 MB), then
  `python control_panel.py allow microphone` and `/listen on`. Loading it adds roughly 50-100 MB
  while listening. Untested here. Skip it if you want zero pretrained models; typing always works.
- **Transfer is weak.** In the new-app test the learner mostly succeeds by exploring efficiently
  (79% without any transfer), so matching icons or words adds little. I told you last time
  transfer was the bigger effect; with the improved explorer that is no longer true.
- Experience is replayed from disk at start-up and never compressed, so it grows over time.

## Suggested next steps
1. Let it learn which clues matter instead of my hand-coded "ignore colour".
2. Put one real, harmless app in a virtual machine and read it through its accessibility tree.
3. Move the policy check into a separate OS-level service.
