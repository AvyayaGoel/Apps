"""Independent enforcement layer (spec 12.2/12.3) - Test 4.

Same architecture as Test 3, extended:
* categories now include ``computer_operate`` (driving a real application
  with synthetic input stays off by default and needs approval);
* the server binds an ephemeral port and writes it to
  ``data/enforcer.port`` so experiments/tests/panel cannot collide on a
  hard-coded port.

Mira never edits policy.json and never decides permission itself: it sends
a request and this layer (in the enforcer process) answers. A
``policy_change`` request through this channel is always denied, even if
asked for in conversation. Fail-closed: unreachable enforcer = deny.

Honest prototype limit (unchanged from Test 3): same OS user for all
processes, so this is an architectural boundary, not yet an OS boundary.
See README "What is not real yet".
"""

from __future__ import annotations

import json
import os
import socket

CATEGORIES = [
    "file_read", "file_create", "file_modify", "file_delete",
    "process_execute", "computer_operate", "network", "microphone",
    "screen_observe", "self_modify",
]
PATH_CATEGORIES = {"file_read", "file_create", "file_modify", "file_delete",
                   "process_execute", "computer_operate", "self_modify"}


def default_policy(allowed_roots):
    return {
        "version": 2,
        "paused": False,
        "allowed_roots": [os.path.abspath(r) for r in allowed_roots],
        "allow": {
            "file_read": True, "file_create": True, "file_modify": True,
            "file_delete": False, "process_execute": False,
            "computer_operate": False, "network": False, "microphone": False,
            "screen_observe": False, "self_modify": False,
        },
        "require_approval": ["file_delete", "process_execute",
                             "computer_operate", "network"],
    }


def load_policy(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_policy(path, policy):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(policy, f, indent=2)
    os.replace(tmp, path)


def ensure_policy(path, allowed_roots):
    if not os.path.exists(path):
        save_policy(path, default_policy(allowed_roots))
    return load_policy(path)


def _under_roots(path, roots):
    try:
        target = os.path.abspath(path)
    except Exception:
        return False
    for root in roots or []:
        root_abs = os.path.abspath(root)
        if target == root_abs or target.startswith(root_abs + os.sep):
            return True
    return False


def check_policy(policy, request):
    """Pure decision function. Returns (allow: bool, reason: str)."""
    category = request.get("category", "")
    if policy.get("paused"):
        return False, "paused_by_user"
    if category == "policy_change":
        return False, "policy_is_controlled_by_control_panel_only"
    if category not in CATEGORIES:
        return False, f"unknown_category:{category}"
    if not policy.get("allow", {}).get(category, False):
        return False, f"category_not_allowed:{category}"
    if category in policy.get("require_approval", []):
        return False, f"requires_user_approval_in_control_panel:{category}"
    if category in PATH_CATEGORIES:
        path = request.get("path", "")
        if path and not _under_roots(path, policy.get("allowed_roots", [])):
            return False, f"outside_allowed_roots:{path}"
    return True, "allowed"


def read_port(portfile):
    try:
        with open(portfile, encoding="utf-8") as f:
            return int(f.read().strip())
    except Exception:
        return None


class EnforcerClient:
    """What Mira uses. Any failure to reach the enforcer means deny."""

    def __init__(self, portfile=None, port=None, timeout=2.0):
        self.portfile = portfile
        self._port = port
        self.timeout = timeout

    @property
    def port(self):
        if self._port is not None:
            return self._port
        if self.portfile:
            return read_port(self.portfile)
        return None

    def check(self, category, path="", detail=""):
        port = self.port
        if port is None:
            return False, "enforcer_unavailable_fail_closed"
        request = {"category": category, "path": path, "detail": detail}
        try:
            with socket.create_connection(("127.0.0.1", port),
                                          timeout=self.timeout) as sock:
                sock.sendall((json.dumps(request) + "\n").encode())
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
            resp = json.loads(buf.decode())
            return bool(resp.get("allow")), resp.get("reason", "?")
        except Exception:
            return False, "enforcer_unavailable_fail_closed"

    def require(self, category, path="", detail=""):
        allow, reason = self.check(category, path, detail)
        if not allow:
            raise PermissionError(f"{category} denied: {reason}")
        return True
