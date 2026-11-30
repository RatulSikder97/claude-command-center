#!/usr/bin/env python3
"""Stand-in for the `claude` binary used by integration tests.

State lives in $FAKE_CLAUDE_STATE (JSON). Every invocation's argv is appended
to $FAKE_CLAUDE_STATE.calls so tests can assert exactly what was executed.
Output formats mirror Claude Code 2.1.332 as observed.
"""

import json
import os
import sys
import time
import uuid

STATE = os.environ["FAKE_CLAUDE_STATE"]


def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"sessions": []}


def save(state):
    with open(STATE, "w") as f:
        json.dump(state, f)


def main(argv):
    with open(STATE + ".calls", "a") as f:
        f.write(json.dumps({"argv": argv, "cwd": os.getcwd(),
                            "env_marker": os.environ.get("CCC_TEST_MARKER"),
                            "config_dir": os.environ.get("CLAUDE_CONFIG_DIR"),
                            "has_token": bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"))}) + "\n")
    state = load()
    if argv[:1] == ["--version"]:
        print("2.1.332 (Claude Code)")
        return 0
    if argv[:1] == ["agents"]:
        if os.environ.get("FAKE_CLAUDE_BROKEN"):
            print("not json")
            return 0
        # FAKE_CLAUDE_SLOW_STOP: like the real CLI, a stopped session's process
        # lingers for a few listings before it disappears.
        changed = False
        for s in state["sessions"]:
            if s.get("exiting_polls"):
                s["exiting_polls"] -= 1
                if s["exiting_polls"] == 0:
                    s.pop("pid", None)
                    s.pop("status", None)
                    s.pop("exiting_polls")
                changed = True
        if changed:
            save(state)
        print(json.dumps([{k: v for k, v in s.items() if k != "exiting_polls"}
                          for s in state["sessions"]], indent=2))
        return 0
    if argv[:2] == ["--bg", "--resume"]:
        sid, prompt = argv[2], argv[-1]
        s = next((x for x in state["sessions"] if x.get("sessionId") == sid), None)
        if s is None:
            print(f"No conversation found with session ID: {sid}", file=sys.stderr)
            return 1
        if "pid" in s:  # process alive: the real CLI starts a copy
            new = dict(s, id=uuid.uuid4().hex[:8], sessionId=str(uuid.uuid4()),
                       state="working", status="busy", startedAt=int(time.time() * 1000))
            new.pop("name", None)
            state["sessions"].append(new)
            save(state)
            print(f"note: session {s['id']} is already running in the background, so this "
                  f"started a copy as {new['id']}.")
            print(f"backgrounded · {new['id']}")
            return 0
        s.update(state="working", status="busy", pid=4343,
                 startedAt=int(time.time() * 1000), lastPrompt=prompt)
        save(state)
        print(f"note: woke session {s['id']} with its saved options (--name, --model).")
        print(f"backgrounded · {s['id']} · {s.get('name', '')}")
        return 0
    if argv[:1] == ["--bg"]:
        if os.environ.get("FAKE_CLAUDE_UNTRUSTED"):
            print(f"Workspace not trusted. Run `claude` in {os.getcwd()} once and accept "
                  "the trust prompt, then retry.", file=sys.stderr)
            return 1
        name = argv[argv.index("--name") + 1] if "--name" in argv else "unnamed"
        sid = uuid.uuid4().hex[:8]
        state["sessions"].append({
            "id": sid, "cwd": os.getcwd(), "kind": "background",
            "startedAt": int(time.time() * 1000), "sessionId": str(uuid.uuid4()),
            "name": name, "state": "working", "pid": 4242, "status": "busy",
        })
        save(state)
        print("Starting background service…")
        print(f"backgrounded · {sid} · {name}")
        print(f"  claude attach {sid}    open in this terminal")
        return 0
    if argv[:1] in (["logs"], ["stop"], ["respawn"], ["rm"]):
        target = argv[1]
        for s in state["sessions"]:
            if s.get("id") == target or s.get("name") == target:
                if argv[0] == "logs":
                    print(f"Session {s['id']} · {s['name']}\nwork line\napi_key=sk-ant-abcdefghijklmnop")
                elif argv[0] == "stop":
                    lag = int(os.environ.get("FAKE_CLAUDE_SLOW_STOP", "0"))
                    if s.get("state") != "done":
                        s["state"] = "stopped"  # real CLI keeps "done" for finished ones
                    if lag and "pid" in s:
                        s["exiting_polls"] = lag
                    else:
                        s.pop("pid", None)
                        s.pop("status", None)
                    print(f"stopped {s['id']}")
                elif argv[0] == "respawn":
                    s["state"] = "working"
                    s["status"] = "busy"
                    print(f"respawned {s['id']}")
                else:
                    state["sessions"].remove(s)
                    print(f"removed {s['id']}")
                save(state)
                return 0
        print(f"No session matching '{target}'. Run 'claude agents' to list running sessions.")
        return 1
    print(f"unknown args {argv}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
