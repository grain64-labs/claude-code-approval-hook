#!/usr/bin/env python3
"""claude-code-approval-hook: a human approval gate for risky tool calls in Claude Code.

Hook mode (called by Claude Code as a PreToolUse hook, JSON on stdin):
  a tool call whose name or arguments match a risky pattern is blocked, a
  pending record is written to .brake/pending/, and the agent is told to wait
  for a person. When a person approves that exact call, the same call is
  allowed once.

Human mode:
  python3 brake.py list                 pending calls
  python3 brake.py show <id>            the full call
  python3 brake.py approve <id>         allow that exact call once
  python3 brake.py deny <id>            drop it
  python3 brake.py log                  every decision, newest last
  python3 brake.py test '<json>'        dry-run a call against the rules

Standard library only. Rules live in brake.rules.json next to this file.
State lives in .brake/ under CLAUDE_PROJECT_DIR (the current directory when
that is not set); BRAKE_DIR moves it.
"""
import hashlib
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
STATE = os.environ.get("BRAKE_DIR") or os.path.join(PROJECT, ".brake")
RULES_FILE = os.environ.get("BRAKE_RULES") or os.path.join(HERE, "brake.rules.json")

DEFAULT_RULES = {
    "tool_name_patterns": [
        r"(?i)(send|reply|forward|broadcast).*(mail|message|(?:^|[_\W])(?:sms|dm)(?:[_\W]|$))",
        r"(?i)(delete|remove|drop|truncate|purge|merge).*(contact|record|lead|deal|company|table|database|(?:^|[_\W])all(?:[_\W]|$))",
        r"(?i)(bulk|batch|mass)",
    ],
    "bash_patterns": [
        r"\bsendmail\b",
        r"\bmail\s+-s\b",
        r"\bswaks\b",
        r"curl[^\n]*(api\.resend\.com|api\.sendgrid\.com|api\.mailgun\.net|smtp)",
        r"(?i)\b(drop|truncate)\s+(table|database)\b",
        # the gate covers itself: the agent cannot approve its own call
        r"brake\.py[\"']?\s+(approve|deny)",
        r"\.brake\b",
        r"BRAKE_(DIR|RULES)",
        r"\b(rm|mv|cp|tee|touch|chmod|ln|truncate|dd|sed\s+-i)\b[^\n]*(approval-hook|\.claude/settings)",
        r">[^\n]*(approval-hook|\.claude/settings)",
    ],
    "write_tools": ["Write", "Edit", "MultiEdit", "NotebookEdit"],
    "write_path_patterns": [
        r"(^|/)\.brake(/|$)",
        r"(^|/)approval-hook/",
        r"(^|/)\.claude/settings(\.local)?\.json$",
    ],
    "allow_tool_names": [],
}


def _valid(rules):
    if not isinstance(rules, dict):
        return False
    for key in ("tool_name_patterns", "bash_patterns", "write_path_patterns"):
        for pat in rules.get(key, []):
            re.compile(pat)
    return True


def load_rules():
    """Rules file merged over the defaults. A rules file that cannot be read
    or compiled falls back to the built-in rules, with a warning, so the gate stays closed."""
    try:
        with open(RULES_FILE) as f:
            rules = json.load(f)
        if not _valid(rules):
            raise ValueError("rules must be a JSON object")
        merged = dict(DEFAULT_RULES)
        merged.update(rules)
        return merged
    except FileNotFoundError:
        return DEFAULT_RULES
    except Exception as e:
        sys.stderr.write("approval-hook: %s is not usable (%s); using the built-in rules.\n" % (RULES_FILE, e))
        return DEFAULT_RULES


def call_id(tool_name, tool_input):
    blob = json.dumps({"t": tool_name, "i": tool_input}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def match(tool_name, tool_input, rules):
    """Return the reason a call is risky, or None."""
    if tool_name in rules.get("allow_tool_names", []):
        return None
    if not isinstance(tool_input, dict):
        tool_input = {}
    if tool_name in rules.get("write_tools", []):
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path") or "")
        for pat in rules.get("write_path_patterns", []):
            if re.search(pat, path):
                return "write to a protected path /%s/" % pat
    if tool_name == "Bash":
        cmd = str(tool_input.get("command", ""))
        for pat in rules["bash_patterns"]:
            if re.search(pat, cmd):
                return "shell command matches /%s/" % pat
        return None
    for pat in rules["tool_name_patterns"]:
        if re.search(pat, tool_name):
            return "tool name matches /%s/" % pat
    return None


def _dir(name):
    p = os.path.join(STATE, name)
    os.makedirs(p, exist_ok=True)
    return p


def _log(entry):
    entry["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(os.path.join(_dir("."), "audit.jsonl"), "a") as f:
        f.write(json.dumps(entry) + "\n")


def hook():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0  # never break the session on malformed input
    if not isinstance(data, dict):
        return 0
    tool = data.get("tool_name", "")
    args = data.get("tool_input", {})
    reason = match(tool, args, load_rules())
    if not reason:
        return 0
    cid = call_id(tool, args)
    approved = os.path.join(_dir("approved"), cid)
    if os.path.exists(approved):
        os.remove(approved)  # one approval, one call
        _log({"id": cid, "tool": tool, "decision": "allowed-after-approval"})
        return 0
    with open(os.path.join(_dir("pending"), cid + ".json"), "w") as f:
        json.dump({"id": cid, "tool": tool, "input": args, "reason": reason}, f, indent=2)
    _log({"id": cid, "tool": tool, "decision": "blocked", "reason": reason})
    sys.stderr.write(
        "BLOCKED by approval-hook (%s). This call needs a person's approval. "
        "Do not retry it and do not look for another way to do the same thing. "
        "Tell the person the call id is %s and wait. After they approve it you may repeat "
        "the identical call once.\n" % (reason, cid)
    )
    return 2


def human(argv):
    cmd = argv[0] if argv else "list"
    if cmd == "list":
        files = sorted(os.listdir(_dir("pending")))
        for fn in files:
            d = json.load(open(os.path.join(STATE, "pending", fn)))
            print(d["id"], d["tool"], "-", d["reason"])
        if not files:
            print("nothing pending")
    elif cmd == "show" and len(argv) > 1:
        p = os.path.join(STATE, "pending", argv[1] + ".json")
        if not os.path.exists(p):
            print("no such call", argv[1])
            return 1
        print(open(p).read())
    elif cmd in ("approve", "deny") and len(argv) > 1:
        cid = argv[1]
        src = os.path.join(_dir("pending"), cid + ".json")
        if not os.path.exists(src):
            print("no pending call", cid)
            return 1
        os.remove(src)
        if cmd == "approve":
            open(os.path.join(_dir("approved"), cid), "w").close()
        _log({"id": cid, "decision": cmd + "d"})
        print(cmd + "d", cid)
    elif cmd == "log":
        p = os.path.join(_dir("."), "audit.jsonl")
        print(open(p).read() if os.path.exists(p) else "empty")
    elif cmd == "test" and len(argv) > 1:
        d = json.loads(argv[1])
        r = match(d.get("tool_name", ""), d.get("tool_input", {}), load_rules())
        print("BLOCK: " + r if r else "allow")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(human(sys.argv[1:]))
    sys.exit(hook())
