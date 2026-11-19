# claude-code-approval-hook

A human approval gate for risky tool calls in Claude Code. One Python file, standard library only.

Your agent can send mail, delete records or run a destructive shell command. With this hook those calls stop, wait in a queue, and run only after a person approves that exact call, once.

```
agent calls mcp__crm__send_email  ->  BLOCKED, id 0989d07eacca
you run: python3 brake.py approve 0989d07eacca
agent repeats the identical call  ->  allowed once, logged
```

Claude Code's own permission prompts ask whoever is at that terminal. This hook adds a queue you approve from a second terminal, one-time approval of that exact call, and an audit log of every decision.

## Install (2 minutes)

Clone this repository, then from its root, with `P` set to the project you want to guard:

```bash
P=/path/to/your-project
mkdir -p "$P/.claude/approval-hook"
cp brake.py brake.rules.json "$P/.claude/approval-hook/"
cat CLAUDE.md.snippet >> "$P/CLAUDE.md"
echo ".brake/" >> "$P/.gitignore"
```

Merge `settings.example.json` into `$P/.claude/settings.json` (it adds the PreToolUse hook). Then, from `$P` in a second terminal, watch the queue:

```bash
python3 .claude/approval-hook/brake.py list      # what is waiting
python3 .claude/approval-hook/brake.py show <id> # the full call
python3 .claude/approval-hook/brake.py approve <id>
python3 .claude/approval-hook/brake.py deny <id>
python3 .claude/approval-hook/brake.py log       # every decision
```

State lives in `.brake/` under `CLAUDE_PROJECT_DIR`, so the queue is the same wherever the agent changes directory (set `BRAKE_DIR` to move it).

## What it catches

Edit `brake.rules.json` to match your tools.

- MCP and other tools whose name looks like send / reply / forward + mail / message / sms / dm
- tools that delete, drop, purge or merge contacts, records, deals, tables
- anything named bulk, batch or mass
- shell commands that call sendmail, swaks, `mail -s`, the Resend / SendGrid / Mailgun APIs, or `drop table`
- the gate itself: an agent command that runs `brake.py approve` or `deny`, touches `.brake/`, or edits the hook files and `.claude/settings*.json` is queued like any other risky call, so the agent cannot approve its own calls through the tools Claude Code hooks see

Test a rule without running anything:

```bash
python3 brake.py test '{"tool_name":"mcp__x__delete_all_contacts","tool_input":{}}'
```

A rules file that cannot be read falls back to the built-in rules with a warning, so the gate stays closed.

## Scope

- Matches tool names and command text: tune `brake.rules.json` to the tools you run.
- Guards the machine it runs on. An agent with unrestricted shell access can still reach around any local hook, so keep `.claude/` out of its reach where you can or use Claude Code's managed settings.
- Built for Claude Code; other agent runtimes take the same idea with their own hook.
- Stops a call before it runs. It does not undo a write that already happened.

## Related

[Deskhand](https://deskhand.grain64.com/?from=claude-code-approval-hook) is a CRM for agents that enforces approval, per-agent keys and revert on the server.

## License

Apache-2.0
