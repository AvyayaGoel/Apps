"""Independent enforcement layer (spec 12.2/12.3) - the policy engine.

The AI never edits policy.json and never decides permission itself. It
*sends a request* here; this code (running in the enforcer process) answers
allow/deny. Policy changes are only possible by editing the file through
the Control Panel - a `policy_change` request through this channel is
always denied, even if the user asks the AI in conversation (spec 12.2).

Fail-closed: if the enforcer cannot be reached, the client denies.

Honest prototype limit: all processes run as the same Windows user, so a
determined process could kill/edit things directly. A real boundary needs
the enforcer as a separate Windows user/service with ACLs on policy.json
and its audit log, and the AI running with only the rights it is granted
(see README "Making the boundary real"). What this module *does* enforce
today is the architecture: single decision point, deny-by-default,
no self-granting, at the point of operation.
"""

from __future__ import annotations

import json
import os
import socket

CATEGORIES = [
    "file_read", "file_create", "file_modify", "file_delete",
    "process_execute", "network", "microphone", "screen_observe",
    "self_modify",
]
PATH_CATEGORIES = {"file_read", "file_create", "file_modify", "file_delete",
                   "process_execute"}
DEFAULT_PORT = 18765


def default_policy(allowed_root):
    return {
        "version": 1,
        "paused": False,
        "allowed_roots": [os.path.abspath(allowed_root)],
        "allow": {
            "file_read": True, "file_create": True, "file_modify": True,
            "file_delete": False, "process_execute": False,
            "network": False, "microphone": False, "screen_observe": False,
            "self_modify": False,
        },
        "require_approval": ["file_delete", "process_execute", "network"],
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


def ensure_policy(path, allowed_root):
    if not os.path.exists(path):
        save_policy(path, default_policy(allowed_root))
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
    allow_map = policy.get("allow", {})
    if not allow_map.get(category, False):
        return False, f"category_not_allowed:{category}"
    if category in policy.get("require_approval", []):
        # Approval is a policy-level, user-set switch in the Control Panel
        # (flip `allow` there). The AI channel carries no approval token.
        return False, f"requires_user_approval_in_control_panel:{category}"
    if category in PATH_CATEGORIES:
        path = request.get("path", "")
        if path and not _under_roots(path, policy.get("allowed_roots", [])):
            return False, f"outside_allowed_roots:{path}"
    return True, "allowed"


class EnforcerClient:
    """What the AI uses. Any failure to reach the enforcer means deny."""

    def __init__(self, port=DEFAULT_PORT, timeout=2.0):
        self.port = port
        self.timeout = timeout

    def check(self, category, path="", detail=""):
        request = {"category": category, "path": path, "detail": detail}
        try:
            with socket.create_connection(("127.0.0.1", self.port),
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
