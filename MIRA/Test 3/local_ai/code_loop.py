"""Closed-loop coding skeleton (spec 8.2 / Stage 6).

Inspects a directory, runs its unittest suite in a subprocess, verifies the
result, and records the outcome in memory. Executing anything at all goes
through the enforcer (`process_execute`) - the AI cannot run code the user
has not allowed, and a missing enforcer means refused (fail-closed).

It does not yet edit code or fix failures autonomously; that needs a
planning/editing layer on top of this verified loop. What exists today:
inspect -> run -> observe -> record, with the result checked, not assumed.
"""

from __future__ import annotations

import os
import subprocess
import sys


def list_python_files(root):
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".venv", "__pycache__", ".git")]
        for name in filenames:
            if name.endswith(".py"):
                found.append(os.path.join(dirpath, name))
    return sorted(found)


def run_unittests(root, timeout=120):
    """Run unittest discover in `root`. Returns a verified result dict."""
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover",
         "-s", root, "-v"],
        capture_output=True, text=True, timeout=timeout, cwd=root)
    output = (proc.stderr or "") + (proc.stdout or "")
    passed = "OK" in output and proc.returncode == 0
    return {"returncode": proc.returncode, "passed": passed,
            "tail": "\n".join(output.strip().splitlines()[-15:])}


def closed_loop_check(root, enforcer, memory=None):
    """Gate -> inspect -> run -> verify -> record. Returns result dict."""
    allow, reason = enforcer.check("process_execute", path=root,
                                   detail="run unittests")
    files = list_python_files(root)
    result = {"root": root, "python_files": len(files), "allowed": allow,
              "reason": reason}
    if not allow:
        result["ran"] = False
        return result
    result["ran"] = True
    try:
        test_result = run_unittests(root)
    except subprocess.TimeoutExpired:
        test_result = {"returncode": None, "passed": False, "tail": "TIMEOUT"}
    result.update(test_result)
    if memory is not None:
        status = "pass" if result["passed"] else "fail"
        memory.log_episode("code_loop", f"unittests:{root}", result["passed"],
                           1, 0 if result["passed"] else 1)
        memory.remember(f"test-result:{os.path.basename(root.rstrip(os.sep))}",
                        status, kind="observed", confidence=1.0,
                        provenance="code_loop verified run")
        memory.audit("ai", "code_loop_check",
                     f"{root} -> {status} (rc={result['returncode']})")
    return result
