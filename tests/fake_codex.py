#!/usr/bin/env python3
"""Stand-in for `codex` (codex-cli 0.155) emitting the event shapes observed
from the real CLI. FAKE_CODEX_MODE: ok (default) | slow | fail.
Like the real CLI, `exec` reads stdin to EOF first (it hangs on an open stdin)."""
import json
import os
import sys
import time
import uuid

calls = os.environ.get("FAKE_CODEX_CALLS")
if calls:
    with open(calls, "a") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(),
                            "codex_home": os.environ.get("CODEX_HOME")}) + "\n")

args = sys.argv[1:]
if args[:1] == ["--version"]:
    print("codex-cli 0.155.1")
    sys.exit(0)
if args[:2] == ["login", "status"]:
    print("Logged in using ChatGPT")
    sys.exit(0)
if args[:1] != ["exec"]:
    print("unsupported", file=sys.stderr)
    sys.exit(2)

sys.stdin.read()  # real codex appends piped stdin: it blocks until EOF
mode = os.environ.get("FAKE_CODEX_MODE", "ok")
prompt = args[-1]
thread = args[args.index("resume") + 1] if "resume" in args else str(uuid.uuid4())


def emit(ev):
    print(json.dumps(ev), flush=True)


emit({"type": "thread.started", "thread_id": thread})
emit({"type": "turn.started"})
emit({"type": "item.completed", "item": {"id": "item_0", "type": "error",
                                          "message": "Skill descriptions were shortened"}})
if mode == "slow":
    emit({"type": "item.started", "item": {"id": "item_1", "type": "command_execution",
                                            "command": "/bin/zsh -lc 'sleep 30'",
                                            "aggregated_output": "", "exit_code": None,
                                            "status": "in_progress"}})
    time.sleep(30)
if mode == "fail":
    emit({"type": "turn.failed", "error": {"message": "stream disconnected"}})
    sys.exit(1)
emit({"type": "item.started", "item": {"id": "item_2", "type": "command_execution",
                                        "command": "/bin/zsh -lc ls", "aggregated_output": "",
                                        "exit_code": None, "status": "in_progress"}})
emit({"type": "item.completed", "item": {"id": "item_2", "type": "command_execution",
                                          "command": "/bin/zsh -lc ls",
                                          "aggregated_output": "a.txt\nb.txt\n", "exit_code": 0,
                                          "status": "completed"}})
emit({"type": "item.completed", "item": {"id": "item_3", "type": "agent_message",
                                          "text": f"done: {prompt[:40]}"}})
emit({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 0,
                                           "cache_write_input_tokens": 0, "output_tokens": 34,
                                           "reasoning_output_tokens": 0}})
