"""Talk to Seed.   python chat.py        (type; replies are spoken)
                   python chat.py --no-voice
                   python chat.py --listen   (needs the microphone permission, see README)"""
import argparse
import os

from seed import Seed
from voice import Listener, Voice

BASE = os.path.dirname(os.path.abspath(__file__))


def spoken(reply):
    lines = reply.split("\n")
    return reply if len(lines) < 4 else lines[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-voice", action="store_true", help="don't speak replies")
    ap.add_argument("--listen", action="store_true", help="listen instead of typing")
    ap.add_argument("--data", default=os.path.join(BASE, "data"))
    args = ap.parse_args()

    seed = Seed(args.data)
    voice = Voice()
    listener = Listener(BASE)
    listening = False

    def status():
        d = seed.policy.load()
        if d is None:
            return "POLICY MISSING: protected actions denied (run: python control_panel.py reset)"
        out = "Voice out: " + ("on, " + voice.label if d["speech_output"] and voice.available and not args.no_voice
                               else "off")
        return out + " | Mic: " + ("ALLOWED" if d["microphone"] else "off (Control Panel)") + \
            " | Memory: " + os.path.join(args.data, "memory.db")

    def start_listening():
        if not seed.policy.allowed("microphone"):
            return "Microphone is off. Allow it with: python control_panel.py allow microphone"
        return listener.check() or None

    print("Seed - local prototype. No cloud, no language model.")
    print(status())
    print("Type /help, say 'bye' to quit. /listen on|off, /voice on|off.\n")
    if args.listen:
        problem = start_listening()
        listening = problem is None
        print(problem or "[mic ON - listening]")
    muted = args.no_voice

    while not seed.done:
        try:
            if listening:
                if not seed.policy.allowed("microphone"):
                    listening = False
                    print("[mic OFF - permission removed]")
                    continue
                voice.wait()  # don't listen to my own voice
                print("[mic ON] ...", end="\r")
                text = listener.listen()
                print(f"You (heard): {text}")
            else:
                text = input("You: ")
        except (EOFError, KeyboardInterrupt):
            break
        low = text.strip().lower()
        if low in ("/listen on", "/listen off", "/voice on", "/voice off"):
            if low.startswith("/listen"):
                if low.endswith("on"):
                    problem = start_listening()
                    listening = problem is None
                    print("Seed:", problem or "Listening. The mic stays on until you say /listen off.")
                else:
                    listening = False
                    print("Seed: Mic off.")
            else:
                muted = low.endswith("off")
                voice.stop() if muted else None
                print("Seed: Voice " + ("off." if muted else "on."))
            continue
        reply = seed.respond(text)
        if reply:
            print("Seed:", reply)
            if not muted and not seed.paused and seed.policy.allowed("speech_output"):
                voice.say(spoken(reply))
    voice.wait()


if __name__ == "__main__":
    main()
