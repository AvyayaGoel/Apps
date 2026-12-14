"""Enforcer server: the separate process that answers permission requests.

Run standalone:  python -m mira.enforcer_server --data-dir data
Test/experiment code may also start it in a thread via start_in_thread().
Every decision is appended to Mira's hash-chained audit log (via a Memory
handle it opens itself - the AI does not write these entries).
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import threading

from .enforcer import check_policy, load_policy
from .memory import Memory


class EnforcerServer:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.policy_path = os.path.join(data_dir, "policy.json")
        self.portfile = os.path.join(data_dir, "enforcer.port")
        self.sock = None
        self.port = None
        self._stop = threading.Event()
        self.memory = Memory(os.path.join(data_dir, "memory.db"))

    def bind(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))  # ephemeral port
        self.sock.listen(16)
        self.sock.settimeout(0.5)
        self.port = self.sock.getsockname()[1]
        os.makedirs(self.data_dir, exist_ok=True)
        with open(self.portfile, "w", encoding="utf-8") as f:
            f.write(str(self.port))
        return self.port

    def _handle(self, request):
        try:
            policy = load_policy(self.policy_path)
        except Exception as exc:  # fail closed
            return {"allow": False, "reason": f"policy_unreadable:{exc}"}
        allow, reason = check_policy(policy, request)
        self.memory.audit(
            "enforcer", "allow" if allow else "deny",
            f"{request.get('category', '?')} path={request.get('path', '')} "
            f"reason={reason}")
        return {"allow": allow, "reason": reason}

    def serve_forever(self):
        if self.sock is None:
            self.bind()
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                try:
                    resp = self._handle(json.loads(buf.decode() or "{}"))
                except Exception as exc:
                    resp = {"allow": False, "reason": f"bad_request:{exc}"}
                conn.sendall((json.dumps(resp) + "\n").encode())

    def shutdown(self):
        self._stop.set()
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        try:
            os.remove(self.portfile)
        except OSError:
            pass
        self.memory.close()


def start_in_thread(data_dir):
    server = EnforcerServer(data_dir)
    server.bind()
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, t


def main():
    ap = argparse.ArgumentParser(description="Mira enforcement layer")
    ap.add_argument("--data-dir", default="data")
    args = ap.parse_args()
    server = EnforcerServer(args.data_dir)
    port = server.bind()
    print(f"enforcer listening on 127.0.0.1:{port} (portfile {server.portfile})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
        print("enforcer stopped")


if __name__ == "__main__":
    main()
