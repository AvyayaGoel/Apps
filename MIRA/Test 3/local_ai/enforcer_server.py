"""Enforcer process:  python -m local_ai.enforcer_server --policy data/policy.json

Separate process, launched by the Control Panel (not by the AI). Reads the
policy fresh on every request, so Control Panel changes apply immediately.
Appends every decision to its own audit file (enforcer_audit.jsonl).
Run standalone:  python -m local_ai.enforcer_server [--policy PATH] [--port N]
"""

from __future__ import annotations

import argparse
import json
import os
import socketserver
import time

from .enforcer import DEFAULT_PORT, check_policy, load_policy


def make_handler(policy_path, audit_path):
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                line = self.rfile.readline().decode().strip()
                request = json.loads(line) if line else {}
            except Exception as exc:
                request, err = {}, str(exc)
            else:
                err = ""
            try:
                policy = load_policy(policy_path)
                allow, reason = check_policy(policy, request)
            except Exception as exc:  # unreadable policy -> deny, never crash-open
                allow, reason = False, f"policy_unreadable:{exc}"
            record = {"ts": time.time(), "request": request,
                      "allow": allow, "reason": reason, "error": err}
            try:
                os.makedirs(os.path.dirname(os.path.abspath(audit_path)),
                            exist_ok=True)
                with open(audit_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record) + "\n")
            except Exception:
                pass
            self.wfile.write((json.dumps(
                {"allow": allow, "reason": reason}) + "\n").encode())

    return Handler


def serve(policy_path, port=DEFAULT_PORT, audit_path=None):
    audit_path = audit_path or os.path.join(
        os.path.dirname(os.path.abspath(policy_path)), "enforcer_audit.jsonl")
    with socketserver.ThreadingTCPServer(
            ("127.0.0.1", port), make_handler(policy_path, audit_path)) as srv:
        srv.allow_reuse_address = True
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--policy", default=os.path.join("data", "policy.json"))
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.policy, args.port)


if __name__ == "__main__":
    main()
