"""Black-box tests: run orch-tick the way cron does, with fake herdr and notify-send in ~/.local/bin."""
import json
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

TICK = Path(__file__).resolve().parent.parent / "orchestrator" / "bin" / "orch-tick"

RECORDER = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    name = os.path.basename(sys.argv[0])
    with open(os.environ["CALLS"], "a") as f:
        f.write(json.dumps([name, *sys.argv[1:]]) + "\\n")
    rc = int(os.environ.get("HERDR_RC", "0")) if name == "herdr" else 0
    # What `orch prompt` looks at: an idle Claude Code with an empty input box, which takes the message.
    if rc == 0 and sys.argv[1:3] == ["agent", "get"]:
        seq = 1 + open(os.environ["CALLS"]).read().count('"prompt"')
        print(json.dumps({"result": {"agent": {"agent": "claude", "agent_status": "idle", "state_change_seq": seq}}}))
    if rc == 0 and sys.argv[1:3] == ["agent", "read"]:
        print("\\u25cf ok\\n" + "\\u2500" * 12 + "\\n\\u276f \\n" + "\\u2500" * 12)
    sys.exit(rc)
""")


@pytest.fixture
def tick(tmp_path):
    home = tmp_path / "home"
    bin_dir = home / ".local/bin"
    bin_dir.mkdir(parents=True)
    for name in ("herdr", "notify-send"):
        (bin_dir / name).write_text(RECORDER)
        (bin_dir / name).chmod(0o755)
    calls_file = tmp_path / "calls.jsonl"

    def run(*args, **env):
        r = subprocess.run(["bash", str(TICK), *args], capture_output=True, text=True,
                           env={"HOME": str(home), "PATH": "/usr/bin:/bin", "CALLS": str(calls_file), **env})
        calls = [json.loads(l) for l in calls_file.read_text().splitlines()] if calls_file.exists() else []
        calls = [c for c in calls if c[1:3] not in (["agent", "get"], ["agent", "read"])]  # only what it does
        log = home / ".local/state/orchestrator/tick.log"
        return r, calls, log.read_text() if log.exists() else ""
    return run


def test_routine_prompt_reaches_the_orchestrator_agent(tick):
    r, calls, log = tick("midday")
    assert r.returncode == 0, r.stderr
    assert len(calls) == 1 and calls[0][:4] == ["herdr", "agent", "prompt", "orchestrator"]
    assert calls[0][4].startswith("[Routine] midday (") and '"Routines" section of your CLAUDE.md' in calls[0][4]
    assert "tick=midday agent=orchestrator" in log and "delivered" in log


def test_agent_and_log_directory_are_configurable(tick, tmp_path):
    r, calls, _ = tick("start", ORCH_AGENT="w1:p1", ORCH_STATE_DIR=str(tmp_path / "state"))
    assert r.returncode == 0, r.stderr
    assert calls[0][3] == "w1:p1"
    assert "tick=start agent=w1:p1" in (tmp_path / "state/tick.log").read_text()


def test_failed_delivery_is_logged_and_notified(tick):
    r, calls, log = tick("wrap-up", HERDR_RC="1")
    assert "FAILED" in log and "delivered" not in log
    notify = [c for c in calls if c[0] == "notify-send"]
    assert notify and "wrap-up" in notify[0][-1]


def test_routine_name_is_required(tick):
    r, calls, _ = tick()
    assert r.returncode != 0 and "routine name required" in r.stderr and calls == []


def test_the_log_follows_xdg_state_home(tick, tmp_path):
    r, calls, _ = tick("midday", XDG_STATE_HOME=str(tmp_path / "xdg-state"))
    assert r.returncode == 0, r.stderr
    log = tmp_path / "xdg-state/orchestrator/tick.log"
    assert log.exists() and "tick=midday agent=orchestrator" in log.read_text()


def test_the_routine_prompt_carries_the_date_and_time_it_was_sent(tick):
    # The orchestrator tells a late or repeated tick from today's by this stamp.
    r, calls, _ = tick("start")
    assert r.returncode == 0, r.stderr
    assert re.match(r"\[Routine\] start \(\d{4}-\d{2}-\d{2} \w{3} \d{2}:\d{2}\)\. ", calls[0][4]), calls[0][4]


def test_a_routine_that_was_typed_but_not_seen_taken_is_not_sent_a_second_time(tmp_path):
    # orch prompt's exit 3. Counted as failed, orch-watch would send the same routine again.
    kit, home = tmp_path / "kit", tmp_path / "home"
    for path, text in (("orchestrator/bin/orch-tick", TICK.read_text()), ("orch/orch", "#!/bin/sh\nexit 3\n")):
        (kit / path).parent.mkdir(parents=True)
        (kit / path).write_text(text)
        (kit / path).chmod(0o755)
    home.mkdir()
    r = subprocess.run(["bash", str(kit / "orchestrator/bin/orch-tick"), "midday"], capture_output=True, text=True,
                       env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
    state = home / ".local/state/orchestrator"
    assert r.returncode == 0 and "FAILED" not in (state / "tick.log").read_text()
    assert not (state / "missed.tsv").exists()


def test_failed_delivery_exits_nonzero(tick):
    r, _, log = tick("midday", HERDR_RC="1")
    assert "FAILED" in log
    assert r.returncode != 0


def test_a_tick_that_cannot_write_its_log_does_not_exit_0(tick, tmp_path):
    # With the log unwritable the routine is not delivered at all; cron must not see that as a success.
    state = tmp_path / "state"
    state.mkdir()
    (state / "tick.log").mkdir()  # opening tick.log for appending fails, as it would on a full or read-only disk
    r, calls, _ = tick("midday", ORCH_STATE_DIR=str(state))
    assert calls == []  # nothing reached herdr
    assert r.returncode != 0, "routine silently not delivered, exit 0"
