"""Closed-loop coding with *verified, learned* repairs (spec 8.2, Stage 6).

Test 3's loop could inspect/run/record but not fix. Test 4 adds the missing
step, honestly scoped:

1. inspect the project, run its tests (gated: ``process_execute``);
2. parse which test failed -> a **failure signature** (test name + the
   normalised source line it exercises);
3. look the signature up in Mira's repair-pattern memory. Patterns enter
   that memory only two ways: the user teaches one (``teach-fix``), or a
   previous application of the same pattern was **verified by passing
   tests** (then its success count grows);
4. apply the best matching pattern **in an isolated copy** of the project;
5. re-run the full suite in the copy. Kept only if everything passes -
   otherwise the copy is discarded and the original is untouched
   (rollback by construction);
6. with ``apply=True`` (and ``file_modify`` permission) the verified file
   is copied back. Default is propose-only.

Refusals are first-class: unknown signature, pattern whose ``find`` text
is not present exactly once, or a patch that does not make all tests pass
-> no edit, with the reason reported. Mira does not invent fixes for
failures it has no verified pattern for. Self-modification of Mira's own
code is a separate, harder gate (``self_modify``, always off by default)
and is never done by this module - see README.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile


def list_python_files(root):
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".venv", "__pycache__", ".git")]
        for name in filenames:
            if name.endswith(".py"):
                found.append(os.path.join(dirpath, name))
    return sorted(found)


def run_unittests(root, timeout=120):
    # -B: never write/read stale bytecode - a patch applied within the
    # same second at the same file size would otherwise be masked by an
    # old .pyc (observed flake in the test suite).
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", root, "-v"],
        capture_output=True, text=True, timeout=timeout, cwd=root)
    output = (proc.stderr or "") + (proc.stdout or "")
    passed = "OK" in output and proc.returncode == 0
    return {"returncode": proc.returncode, "passed": passed,
            "tail": "\n".join(output.strip().splitlines()[-25:])}


def failure_signature(output, root):
    """Test name + normalised failing source line, or None.

    Normalisation masks numbers/strings so the same bug with different
    test data produces the same signature (that is the generalisation).
    """
    m = re.search(r"(?:FAIL|ERROR):\s+(test_\w+)", output)
    if not m:
        return None
    test_name = m.group(1)
    # the exercised function: first non-test traceback frame if present,
    # else the function called on the failing assert line (assertEqual
    # tracebacks have no frame inside the function under test)
    line = None
    for lm in re.finditer(r'File ".*?", line \d+, in (\w+)', output):
        fn = lm.group(1)
        if not fn.startswith("test"):
            line = fn
            break
    if line is None:
        skip = {"assertEqual", "assertTrue", "assertFalse", "assertIn",
                "assertRaises", "self", "Traceback"}
        for cm in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", output):
            if cm.group(1) not in skip and not cm.group(1).startswith("test"):
                line = cm.group(1)
                break
    norm = re.sub(r"\d+(\.\d+)?", "N", test_name)
    return f"{norm}|{line or '?'}", test_name


def _apply_patch(root, find_text, replace_text):
    """Apply an exact, unique text replacement somewhere under root.
    Returns (filepath, count) or (None, reason)."""
    hits = []
    for path in list_python_files(root):
        if os.path.basename(path).startswith("test_"):
            continue
        text = open(path, encoding="utf-8").read()
        n = text.count(find_text)
        if n:
            hits.append((path, n))
    total = sum(n for _, n in hits)
    if total != 1:
        return None, f"find_text occurs {total} times (need exactly 1)"
    path = hits[0][0]
    text = open(path, encoding="utf-8").read()
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.replace(find_text, replace_text, 1))
    return path, "applied"


def closed_loop_fix(root, enforcer, memory, apply=False, work_parent=None,
                    audit_actor="ai"):
    """Diagnose -> match learned pattern -> patch copy -> verify -> keep/rollback."""
    root = os.path.abspath(root)
    result = {"root": root, "apply": apply}
    allow, reason = enforcer.check("process_execute", path=root,
                                   detail="run unittests for code loop")
    result.update(allowed=allow, reason=reason)
    if not allow:
        result["status"] = "refused_no_permission"
        return result

    before = run_unittests(root)
    result["before_passed"] = before["passed"]
    result["before_tail"] = before["tail"]
    if before["passed"]:
        result["status"] = "already_passing"
        memory.log_episode("code_loop", f"check:{root}", True, 1, 0)
        memory.audit(audit_actor, "code_loop_check", f"{root} -> pass")
        return result

    sig_info = failure_signature(before["tail"], root)
    if not sig_info:
        result["status"] = "no_signature_parsed"
        return result
    signature, test_name = sig_info
    result["signature"] = signature
    pattern = memory.find_repair(signature)
    if not pattern:
        result["status"] = "no_learned_repair_for_signature"
        memory.audit(audit_actor, "code_loop_no_pattern",
                     f"{signature} in {root}")
        return result
    result["pattern"] = {"find": pattern["find_text"],
                         "replace": pattern["replace_text"],
                         "hits": pattern["hits"],
                         "successes": pattern["successes"]}

    # isolated copy - the original cannot be damaged by a bad patch
    parent = work_parent or tempfile.mkdtemp(prefix="mira_code_loop_")
    copy_root = os.path.join(parent, "project_copy")
    if os.path.isdir(copy_root):
        shutil.rmtree(copy_root)
    shutil.copytree(root, copy_root,
                    ignore=shutil.ignore_patterns("__pycache__", ".git"))

    patched_rel, patch_result = _apply_patch(
        copy_root, pattern["find_text"], pattern["replace_text"])
    if patched_rel is None:
        result["status"] = f"patch_refused:{patch_result}"
        shutil.rmtree(parent, ignore_errors=True)
        return result
    rel = os.path.relpath(patched_rel, copy_root)

    after = run_unittests(copy_root)
    result["after_passed"] = after["passed"]
    result["after_tail"] = after["tail"]
    result["patched_file"] = rel
    if not after["passed"]:
        result["status"] = "patch_rejected_tests_still_fail_rolled_back"
        memory.audit(audit_actor, "code_loop_patch_rejected",
                     f"{signature} in {root}")
        shutil.rmtree(parent, ignore_errors=True)
        return result

    # verified: reinforce the pattern with evidence (spec 5.3 record learning)
    memory.repair_success(signature)
    memory.log_episode("code_loop", f"fix:{root}:{signature}", True, 2, 1)
    memory.audit(audit_actor, "code_loop_patch_verified",
                 f"{signature} in {root} file={rel}")

    if apply:
        allow_m, reason_m = enforcer.check(
            "file_modify", path=os.path.join(root, rel),
            detail="copy verified patch back")
        if not allow_m:
            result["status"] = f"verified_but_copy_back_denied:{reason_m}"
            result["copy_kept_at"] = copy_root
            return result
        shutil.copyfile(patched_rel, os.path.join(root, rel))
        shutil.rmtree(os.path.join(root, "__pycache__"),
                      ignore_errors=True)  # no stale bytecode survives a patch
        result["status"] = "fixed_applied_and_verified"
        shutil.rmtree(parent, ignore_errors=True)
    else:
        result["status"] = "fixed_verified_in_copy_propose_only"
        result["copy_kept_at"] = copy_root
    return result
