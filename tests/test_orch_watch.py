"""Black-box tests: run orch-watch the way cron does (and orch-tick, slack-dm), with a fake herdr that keeps the
agents' state and, for the Slack cases, the fake Slack of test_slack_dm.py."""
import fcntl
import json
import os
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from test_slack_dm import TOKEN, USER, FakeSlack

ROOT = Path(__file__).resolve().parent.parent
WATCH = ROOT / "orchestrator/bin/orch-watch"
TICK = ROOT / "orchestrator/bin/orch-tick"
SLACK_DM = ROOT / "slack-dm/slack-dm"

HERDR = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys, time
    path = os.environ["HERD"]
    herd = json.load(open(path))
    args = sys.argv[1:]
    machine = None
    if args[:1] == ["--machine"]:
        machine, args = args[1], args[2:]
    herd["calls"].append(([machine] if machine else []) + args)
    agents = herd["machines"][machine] if machine else herd["agents"]

    def done(result=None, out=None):
        json.dump(herd, open(path, "w"))
        sys.stdout.write(out if out is not None else json.dumps({"result": result or {}}))
        sys.exit(0)

    def fail(code):
        json.dump(herd, open(path, "w"))
        sys.stderr.write(json.dumps({"error": {"code": code, "message": code}}))
        sys.exit(1)

    def find(target):
        for a in agents:
            if target in (a.get("name"), a["pane_id"]):
                return a
        fail("agent_not_found")

    def public(a):
        return {k: v for k, v in a.items() if k not in ("screen", "ansi", "box", "held", "old", "old_until")}

    def move(a, status):
        a["state_change_seq"] += 1
        a["agent_status"] = status

    verb = args[:2]
    if herd.get("down"):
        fail("server_not_running")
    if verb == ["agent", "list"]:
        done({"agents": [public(a) for a in agents]})
    if verb == ["agent", "get"]:
        done({"agent": public(find(args[2]))})
    if verb == ["agent", "read"]:
        a = find(args[2])
        if a.get("old_until", 0) > time.time():  # not redrawn yet
            done(out=a["old"])
        done(out=a.get("ansi") if "--format" in args and "ansi" in a else a["screen"])
    if verb == ["agent", "prompt"]:
        a = find(args[2])
        if a["agent_status"] == "blocked":
            fail("agent_blocked")
        herd["prompts"].append(args[3])
        herd.setdefault("typed_into", []).append(a["screen"])
        if "held" in a and not herd.get("stays_stashed"):  # Claude Code puts a stashed prompt back
            a["screen"] = a.pop("held")
        if herd.get("fails_at_once"):  # the turn ends before herdr sees it: no new state_change_seq
            a["screen"] = a["screen"].replace("───", "❯ " + args[3] + "\\n\\n∷ API Error: 403\\n\\n───", 1)
            done()
        move(a, "working")
        done()
    if verb == ["agent", "send-keys"]:
        a = find(args[2])
        if args[3] == "ctrl+s":  # Claude Code's stash: takes the box's text away, or brings it back
            if herd.get("slow_redraw"):  # like the real one: the screen changes a moment after the key
                a["old"], a["old_until"] = a["screen"], time.time() + 1
            if "held" in a:
                a["screen"] = a.pop("held")
            else:
                a["held"] = a["screen"]
                if herd.get("classic"):  # that renderer writes the label at the end of a row under the box
                    a["screen"] = herd["fresh_screen"] + "  used 93% of your limit ·… · draft stashed\\n"
                else:
                    a["screen"] = herd["fresh_screen"].replace("\\n───", "\\n          draft stashed\\n───", 1)
        if args[3] == "esc":
            move(a, "idle")
            a["screen"] = herd["fresh_screen"]  # the box is gone, the input box is drawn again
        done()
    if verb == ["agent", "rename"]:
        find(args[2])["name"] = args[3]
        done()
    if verb == ["agent", "start"]:
        pane = args[args.index("--pane") + 1]
        if pane not in herd["panes"]:
            fail("pane_not_found")
        if herd.get("start_stops"):  # like herdr: the agent is there, at a question, and keeps the name
            agents.append({"name": args[2], "pane_id": pane, "agent": "claude", "agent_status": "blocked",
                           "cwd": herd["cwd"], "state_change_seq": 1, "terminal_id": "new", "screen": "Resume?"})
            fail("agent_not_ready")
        agents.append({"name": args[2], "pane_id": pane, "agent": "claude", "agent_status": "idle", "cwd": herd["cwd"],
                       "state_change_seq": 1, "terminal_id": "new", "screen": herd["fresh_screen"]})
        done()
    if verb == ["pane", "list"]:
        done({"panes": [{"pane_id": p} for p in herd["panes"]]})
    if verb == ["workspace", "create"]:
        herd["panes"].append("w9:p1")
        done({"root_pane": {"pane_id": "w9:p1"}})
    done()
""")

RULE = "─" * 60


def screen(turn="● ok", box="", prompt="do it"):
    """A Claude Code screen: the last prompt, its turn, the input box, the status line."""
    return f"❯ {prompt}\n\n{turn}\n\n{RULE}\n❯\u00a0{box}\n{RULE}\n  Opus | 4% of 1000k tokens\n"


def ansi(screen_text, box):
    """The screen as `agent read --format ansi` gives it: grey rules, and `box` (with its own colours) after ❯."""
    grey = "\x1b[0m\x1b[38;2;138;138;138m"
    return (screen_text.replace(RULE, f"{grey}{RULE}\x1b[0m")
            .replace(f"{RULE}\x1b[0m\n❯\u00a0", f"{RULE}\x1b[0m\n❯\u00a0{box}", 1).replace("\n", "\r\n"))


def agent(name, status="idle", seq=1, turn=None, text=None, pane=None, **more):
    """One row of `herdr agent list`, with its screen. turn: completion_seq of the last turn that ended."""
    a = {"name": name, "pane_id": pane or f"w1:{name}", "agent": "claude", "agent_status": status,
         "state_change_seq": seq, "terminal_id": f"term-{name}", "cwd": "/nowhere",
         "screen": text if text is not None else screen(), **more}
    if turn:
        a["completion_seq"] = turn
    return a


class Herd:
    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.cwd = self.home / "code/orchestrator"
        self.cwd.mkdir(parents=True)
        self.state = self.home / ".local/state/orchestrator"
        self.state.mkdir(parents=True)
        bin_dir = self.home / ".local/bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "herdr").write_text(HERDR)
        (bin_dir / "herdr").chmod(0o755)
        (bin_dir / "notify-send").write_text("#!/bin/sh\n")
        (bin_dir / "notify-send").chmod(0o755)
        self.path = tmp_path / "herd.json"
        self.write({"agents": [], "machines": {}, "panes": [], "prompts": [], "calls": [], "cwd": str(self.cwd),
                    "fresh_screen": screen("● welcome back")})
        # "python3" of the tests' interpreter comes first, so that the fake herdr runs where /usr/bin has none
        self.env = {"HOME": str(self.home), "HERD": str(self.path),
                    "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin"}

    def read(self):
        return json.loads(self.path.read_text())

    def write(self, herd):
        self.path.write_text(json.dumps(herd))

    def set(self, *agents, **more):
        herd = self.read()
        herd.update(more)
        herd["agents"] = list(agents)
        herd["panes"] = sorted(set(herd["panes"]) | {a["pane_id"] for a in agents})
        self.write(herd)

    def orchestrator(self, status="idle", **more):
        more.setdefault("cwd", str(self.cwd))
        return agent("orchestrator", status, **more)

    def dispatch(self, name, machine=None, agent_args=()):
        with open(self.state / "dispatch.jsonl", "a") as f:
            f.write(json.dumps({"name": name, "machine": machine, "agent_args": list(agent_args)}) + "\n")

    def retired(self, name, machine=None):  # the row orch retire writes
        with open(self.state / "dispatch.jsonl", "a") as f:
            f.write(json.dumps({"name": name, "machine": machine, "retired": True}) + "\n")

    def watch(self, times=1, **env):
        for _ in range(times):
            r = subprocess.run([sys.executable, str(WATCH)], capture_output=True, text=True,
                               env={**self.env, **env}, timeout=60)
            assert r.returncode == 0 and not r.stderr, r.stderr
            herd = self.read()
            for a in herd["agents"]:  # the orchestrator has answered by the next minute
                if a["name"] == "orchestrator" and a["agent_status"] == "working" and not herd.get("busy"):
                    a["agent_status"] = "idle"
            self.write(herd)

    def told(self):
        """The messages sent to the orchestrator, without the time each one carries."""
        return [re.sub(r"^\[Watch \d\d:\d\d\]", "[Watch]", p) for p in self.read()["prompts"]]

    def calls(self, *verb):
        return [c for c in self.read()["calls"] if c[:len(verb)] == list(verb)]

    def log(self):
        path = self.state / "watch.log"
        return path.read_text() if path.exists() else ""


@pytest.fixture
def herd(tmp_path):
    return Herd(tmp_path)


def installed(herd, *names):
    """orch-watch has already run once, with these agents dispatched and working."""
    for name in names:
        herd.dispatch(name)
    herd.set(herd.orchestrator(), *[agent(n, "working") for n in names])
    herd.watch()


# The agents

def test_a_finished_turn_is_told_once_with_the_command_that_shows_it(herd):
    installed(herd, "x-fix")
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=3, turn=3))
    herd.watch()
    assert herd.told() == []  # a turn may go on a moment later: told on the second look
    herd.watch()
    assert herd.told() == ["[Watch] x-fix finished a turn: ~/.claude/skills/orch/orch collect x-fix"]
    herd.watch(2)
    herd.set(herd.orchestrator(), agent("x-fix", "idle", seq=4, turn=3))  # the user looked at it: the same turn
    herd.watch(2)
    assert len(herd.told()) == 1
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=8, turn=8))  # a follow-up's turn
    herd.watch(2)
    assert len(herd.told()) == 2


def test_news_of_the_same_minute_go_in_one_message(herd):
    installed(herd, "a-one", "b-two")
    herd.set(herd.orchestrator(), agent("a-one", "done", seq=3, turn=3), agent("b-two", "blocked", seq=4))
    herd.watch(2)
    assert herd.told() == ["[Watch] a-one finished a turn: ~/.claude/skills/orch/orch collect a-one | "
                           "b-two is stopped at a box: herdr agent read b-two --source visible"]


def test_a_reply_that_starts_with_the_marker_says_the_agent_asks(herd):
    installed(herd, "x-fix")
    asks = screen("● [NEEDS ORCHESTRATOR] Which database?\n\n✻ Worked for 1m")
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=3, turn=3, text=asks))
    herd.watch(2)
    assert herd.told() == ["[Watch] x-fix asks for you [NEEDS ORCHESTRATOR]: ~/.claude/skills/orch/orch collect x-fix"]


def test_a_marker_the_agent_only_quotes_or_an_earlier_turn_had_is_no_question(herd):
    installed(herd, "x-fix")
    quoted = ("❯ first\n\n● [NEEDS ORCHESTRATOR] Which one?\n\n" +
              screen("● Done. The footer says to start with [NEEDS ORCHESTRATOR] when stuck."))
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=3, turn=3, text=quoted))
    herd.watch(2)
    assert herd.told() == ["[Watch] x-fix finished a turn: ~/.claude/skills/orch/orch collect x-fix"]


@pytest.mark.parametrize("waiting", [
    screen("● Started them.\n\n✻ Waiting for 2 background agents to finish"),
    screen("● Reading it in the background.") + "  ● main\n  ◯ load-handover  Reading …\n",
])
def test_a_turn_that_waits_for_background_agents_is_not_over(herd, waiting):
    installed(herd, "x-fix")
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=3, turn=3, text=waiting))
    herd.watch(3)
    assert herd.told() == []
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=7, turn=7))
    herd.watch(2)
    assert len(herd.told()) == 1


# the row Claude Code 2.1.352 writes when a turn ends while a background command of the agent's still runs
SHELL_LEFT = "● STARTED\n\n✻ Cooked for 4s · done 12:24 PM · 1 shell still running"


def test_a_turn_that_leaves_a_background_command_running_is_told_when_that_is_over(herd):
    installed(herd, "x-fix")
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=3, turn=3, text=screen(SHELL_LEFT)))
    herd.watch(3)
    assert herd.told() == []
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=7, turn=7, text=screen("● FINISHED")))
    herd.watch(3)
    assert herd.told() == ["[Watch] x-fix finished a turn: ~/.claude/skills/orch/orch collect x-fix"]


def test_a_background_command_that_never_ends_holds_the_news_for_six_waits_only(herd):
    installed(herd, "x-fix")
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=3, turn=3, text=screen(SHELL_LEFT)))
    herd.watch(3)
    herd.watch(2, ORCH_WATCH_WAIT="0")
    assert herd.told() == ["[Watch] x-fix finished a turn: ~/.claude/skills/orch/orch collect x-fix"]


def test_a_question_is_told_although_a_background_command_still_runs(herd):
    installed(herd, "x-fix")
    asks = screen("● [NEEDS ORCHESTRATOR] Which port?\n\n✻ Cooked for 4s · done 1:00 PM · 2 shells still running")
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=3, turn=3, text=asks))
    herd.watch(2)
    assert herd.told() == ["[Watch] x-fix asks for you [NEEDS ORCHESTRATOR]: ~/.claude/skills/orch/orch collect x-fix"]


def test_only_dispatched_agents_that_are_still_there_are_told(herd):
    installed(herd, "x-fix")
    herd.retired("x-fix")
    herd.set(herd.orchestrator(), agent("by-hand", "done", seq=3, turn=3))  # never dispatched
    herd.watch(3)
    assert herd.told() == []


def test_an_agent_that_is_gone_while_it_worked_is_told(herd):
    # Its Claude Code was killed (no memory left) or its pane was closed. orch retire never closes a working agent.
    installed(herd, "x-fix")
    herd.set(herd.orchestrator())
    herd.watch(3)
    [message] = herd.told()
    assert "x-fix" in message


def test_an_agent_missing_at_one_look_only_is_not_told_as_gone(herd):
    # One that has just finished and is being retired: its row in dispatch.jsonl comes a moment later.
    installed(herd, "x-fix")
    herd.set(herd.orchestrator())
    herd.watch()
    assert herd.told() == []


def test_what_ended_before_the_first_run_is_not_news_but_a_box_is(herd):
    herd.dispatch("old")
    herd.dispatch("stuck")
    herd.set(herd.orchestrator(), agent("old", "done", seq=3, turn=3), agent("stuck", "blocked", seq=4))
    herd.watch(3)
    assert herd.told() == ["[Watch] stuck is stopped at a box: herdr agent read stuck --source visible"]


def test_an_agent_on_a_saved_machine_is_told_with_the_machine_in_the_commands(herd):
    herd.set(herd.orchestrator(), machines={"box": [agent("far", "working")]})
    herd.dispatch("far", machine="box")
    herd.watch()
    herd.set(herd.orchestrator(), machines={"box": [agent("far", "done", seq=3, turn=3)]})
    herd.watch(2)
    assert herd.told() == ["[Watch] far on box finished a turn: ~/.claude/skills/orch/orch --machine box collect far"]


def test_news_wait_while_the_orchestrator_is_gone_or_at_a_box(herd):
    installed(herd, "x-fix")
    herd.set(herd.orchestrator("blocked"), agent("x-fix", "done", seq=3, turn=3))
    herd.watch(3)
    assert herd.told() == []
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=3, turn=3))
    herd.watch()
    assert herd.told() == ["[Watch] x-fix finished a turn: ~/.claude/skills/orch/orch collect x-fix"]


# The input box

def test_nothing_is_typed_while_the_input_box_holds_the_users_text(herd):
    installed(herd, "x-fix")
    text = screen(box="half a sentence")
    herd.set(herd.orchestrator(text=text, ansi=ansi(screen(), "half a sentence")),
             agent("x-fix", "done", seq=3, turn=3))
    herd.watch(3)
    assert herd.told() == [] and herd.calls("agent", "send-keys") == []
    herd.set(herd.orchestrator(), agent("x-fix", "done", seq=3, turn=3))
    herd.watch()
    assert len(herd.told()) == 1


@pytest.mark.parametrize("ghost", [
    "\x1b[0m\x1b[38;2;95;95;95mOnce fixed, send a message\x1b[0m",  # a suggestion, light theme
    "\x1b[0m\x1b[7mT\x1b[0m\x1b[2mry \"fix the tests\"\x1b[0m",  # the cursor on a dim placeholder
    "\x1b[0m\x1b[38;5;245mPress up to edit queued messages\x1b[0m",
])
def test_grey_text_in_the_input_box_is_not_the_users(herd, ghost):
    installed(herd, "x-fix")
    herd.set(herd.orchestrator(text=screen(box="Some grey words"), ansi=ansi(screen(), ghost)),
             agent("x-fix", "done", seq=3, turn=3))
    herd.watch(2)
    assert len(herd.told()) == 1


def test_a_coloured_command_the_user_typed_is_theirs(herd):
    installed(herd, "x-fix")
    typed = "\x1b[0m\x1b[38;2;87;105;247m/clear\x1b[0m"
    herd.set(herd.orchestrator(ansi=ansi(screen(), typed)), agent("x-fix", "done", seq=3, turn=3))
    herd.watch(3)
    assert herd.told() == []


def test_a_message_left_in_the_box_by_a_script_gets_its_enter(herd):
    installed(herd, "x-fix")
    lost = "[Routine] midday (2026-01-05 Mon 14:00). Run it."
    herd.set(herd.orchestrator(text=screen(box=lost)), agent("x-fix", "done", seq=3, turn=3))
    herd.watch(2)
    assert herd.calls("agent", "send-keys") == [["agent", "send-keys", "orchestrator", "enter"]]
    assert herd.told() == []


# The orchestrator itself

BOX = f"""● I need your approval.
  Here is what the conversation said before the box.

{RULE}
 Bash command
 rm -r build
{"╌" * 60}
 Do you want to proceed?
 ❯ 1. Yes
   2. No
 Esc to cancel
"""


def test_a_box_gets_esc_only_after_it_stood_for_the_wait_and_then_the_orchestrator_is_told(herd):
    herd.set(herd.orchestrator("blocked", seq=5, text=BOX))
    herd.watch(2)  # 300 s by default
    assert herd.calls("agent", "send-keys") == [] and herd.told() == []
    herd.watch(ORCH_WATCH_WAIT="0")
    assert herd.calls("agent", "send-keys") == [["agent", "send-keys", "orchestrator", "esc"]]
    [message] = herd.told()
    assert message.startswith("[Watch] You stopped at a box") and "rm -r build" in message and "Slack" in message
    assert "the conversation said" not in message
    assert "Esc on a box" in herd.log()


def test_the_wait_starts_again_for_a_new_box(herd):
    herd.set(herd.orchestrator("blocked", seq=5, text=BOX))
    herd.watch()
    time.sleep(1.2)
    herd.set(herd.orchestrator("blocked", seq=9, text=BOX))  # the first one was answered, this is another
    herd.watch(ORCH_WATCH_WAIT="1")
    assert herd.calls("agent", "send-keys") == []


def gone(herd, **more):
    """The orchestrator was seen once, then its Claude Code is gone."""
    herd.set(herd.orchestrator(pane="w1:p1"))
    herd.watch()
    herd.set(**more)


def test_an_orchestrator_that_exited_is_continued_in_its_pane_and_told(herd):
    herd.dispatch("orchestrator", agent_args=["--model", "opus"])
    gone(herd)
    herd.watch()
    assert herd.calls("agent", "start") == [["agent", "start", "orchestrator", "--kind", "claude", "--pane", "w1:p1",
                                             "--timeout", "60000", "--", "--continue", "--model", "opus"]]
    assert herd.calls("workspace", "create") == []
    [message] = herd.told()
    assert message.startswith("[Watch] You had exited") and "claude --continue" in message


def test_a_closed_pane_gets_a_new_workspace_in_the_same_directory(herd):
    gone(herd, panes=[])
    herd.watch()
    [create] = herd.calls("workspace", "create")
    assert create[2:4] == ["--cwd", str(herd.cwd)]
    assert herd.calls("agent", "start")[0][6] == "w9:p1"
    assert len(herd.told()) == 1


def test_an_orchestrator_never_seen_is_not_started(herd):
    herd.watch(3)
    assert herd.calls("agent", "start") == [] and herd.calls("workspace", "create") == []


def test_an_agent_that_lost_its_name_in_a_herdr_restart_is_named_again_not_doubled(herd):
    gone(herd)
    herd.set(dict(herd.orchestrator(pane="w1:p1"), name=None))
    herd.watch()
    assert herd.calls("agent", "rename") == [["agent", "rename", "w1:p1", "orchestrator"]]
    assert herd.calls("agent", "start") == []


def test_a_herdr_that_does_not_run_is_logged_once(herd):
    herd.set(down=True)
    herd.watch(3)
    assert herd.log().count("server_not_running") == 1


def test_a_failure_that_does_not_stop_the_round_is_logged_once(herd):
    herd.set(herd.orchestrator())  # no Slack is set up here: slack-dm fails every time
    herd.watch(3)
    assert herd.log().count("slack-dm unread failed") == 1


def test_a_start_that_stops_at_a_question_still_tells_the_orchestrator_once_later(herd):
    gone(herd)
    herd.set(start_stops=True)
    herd.watch(2)
    herd.watch(ORCH_WATCH_WAIT="0")  # the question gets Esc like any box
    [message] = herd.told()
    assert message.count("You had exited") == 1 and len(herd.calls("agent", "start")) == 1


def test_a_run_while_another_still_works_does_nothing(herd):
    with open(herd.state / "watch.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        herd.watch()
    assert herd.calls() == []


# Routines

def test_a_routine_orch_tick_could_not_deliver_is_sent_late_once(herd):
    herd.set(herd.orchestrator("blocked"))
    for _ in range(2):
        r = subprocess.run(["bash", str(TICK), "midday"], capture_output=True, text=True, env=herd.env, timeout=30)
        assert r.returncode == 1
    herd.watch()
    assert herd.told() == []
    herd.set(herd.orchestrator())
    herd.watch(3)
    [message] = herd.told()
    assert message.count("[Routine, sent late] midday was due ") == 1 and '"Routines"' in message


def test_a_routine_does_not_send_what_the_user_was_still_typing(herd):
    # Real run: the box held "delete the handoffs folder in ~/code/app, but only after", and the folder was deleted.
    herd.set(herd.orchestrator(text=screen(box="delete the folder, but only after")))
    subprocess.run(["bash", str(TICK), "midday"], capture_output=True, text=True, env=herd.env, timeout=30)
    assert herd.told() == []
    herd.set(herd.orchestrator())
    herd.watch()
    [message] = herd.told()
    assert "midday" in message


# API errors

LOST = screen("● Let me look.\n\n∷ API Error: Connection lost mid-response.")


def test_an_api_error_gets_go_on_after_the_wait_at_most_three_times(herd):
    herd.set(herd.orchestrator(text=LOST))
    herd.watch()
    assert herd.told() == []  # not before the wait
    for _ in range(5):
        herd.watch(ORCH_WATCH_WAIT="0")
    assert herd.told() == ["[Watch] Your last turn stopped on an API Error. Please go on."] * 3
    herd.set(herd.orchestrator(text=screen("● Done.")))
    herd.watch()
    herd.set(herd.orchestrator(text=LOST))
    herd.watch(ORCH_WATCH_WAIT="0")
    assert len(herd.told()) == 4  # a new error after a good turn counts from nought


def test_a_go_on_that_fails_at_once_still_counts_as_one_of_the_three(herd):
    # With the API down the turn ends before herdr sees it start, so `orch prompt` cannot tell that it was taken.
    (herd.home / "sitecustomize.py").write_text(
        "import sys, time\n"
        "if sys.argv[0].endswith('/orch'):\n"  # orch's 60 s wait, on a clock that runs ahead
        "    now = [0.0]\n"
        "    time.monotonic = lambda: now[0]\n"
        "    time.sleep = lambda s: now.__setitem__(0, now[0] + max(s, 20))\n")
    herd.set(herd.orchestrator(text=LOST), fails_at_once=True)
    for _ in range(6):
        herd.watch(ORCH_WATCH_WAIT="0", PYTHONPATH=str(herd.home))
    assert len(herd.told()) == 3


def test_an_api_error_the_orchestrator_went_past_or_only_wrote_about_is_left_alone(herd):
    for turn in ("∷ API Error: 529 Overloaded\n\n● Retried, all good.", "● The log says API Error: 403 twice."):
        herd.set(herd.orchestrator(text=screen(turn)))
        herd.watch(2, ORCH_WATCH_WAIT="0")
    assert herd.told() == []


# Slack

@pytest.fixture
def slack(herd):
    fake = FakeSlack()
    conf = herd.home / ".config/slack-dm"
    conf.mkdir(parents=True)
    (conf / "config").write_text(f"SLACK_DM_USER={USER}\n")
    (conf / "token").write_text(TOKEN + "\n")
    fake.channels = [{"id": "C9", "name": "orchestrator"}]
    herd.env["SLACK_DM_API"] = fake.url
    yield fake
    fake.server.shutdown()


def message(age, text="20.1.A"):
    return {"ts": f"{time.time() - age:.6f}", "user": USER, "text": text}


def test_slack_messages_unread_for_two_minutes_are_pointed_out_and_stay_unread(herd, slack):
    herd.set(herd.orchestrator())
    slack.history = [message(30)]
    herd.watch(2)
    assert herd.told() == []  # the orchestrator's own watch has two minutes
    slack.history = [message(200)]
    herd.watch(3)
    [notice] = herd.told()  # once, not every minute
    assert notice.startswith("[Watch] Unread on Slack") and "SLACK UNREAD 1 (oldest " in notice
    command = notice.split("read them with: ", 1)[1]
    r = subprocess.run(["bash", "-c", command], capture_output=True, text=True, env=herd.env, timeout=60)
    assert "20.1.A" in r.stdout, r.stderr  # nothing was marked read, and the command reads it as it is


def test_the_slack_notice_says_that_the_user_does_not_see_the_screen(herd, slack):
    # Real run: a small model wrote its question to the user only on its own screen.
    names = [f"stuck-{i}" for i in range(12)]  # enough news to fill the message to its limit
    for name in names:
        herd.dispatch(name)
    herd.set(herd.orchestrator(), *[agent(n, "blocked", seq=4) for n in names])
    herd.watch()  # a box is told at the second look: the news and the notice then go out together
    slack.history = [message(200)]
    herd.watch(8)
    messages = herd.read()["prompts"]
    assert "the user does not see this screen" in messages[0] and "stuck-0" in messages[0]
    assert "in the language the user writes in" in messages[0]
    assert all(len(m) <= 800 for m in messages), [len(m) for m in messages]  # longer: folded to "[Pasted text]"
    assert all(sum(f"agent read {n} " in m for m in messages) == 1 for n in names)


def test_slack_is_not_looked_at_while_the_orchestrator_works(herd, slack):
    herd.set(herd.orchestrator("working"), busy=True)
    slack.history = [message(200)]
    herd.watch(2)
    assert herd.told() == [] and slack.auth == []


def test_unread_prints_one_line_and_changes_nothing(tmp_path, herd, slack):
    def dm(*args, who="Orchestrator"):
        r = subprocess.run(["bash", str(SLACK_DM), "--channel", "#orchestrator", "--as", who, *args],
                           capture_output=True, text=True, env=herd.env, cwd=tmp_path, timeout=60)
        assert r.returncode == 0, r.stderr
        return r.stdout

    assert dm("unread") == ""
    slack.history = [message(60, "one"), message(40, "two"), {"ts": f"{time.time():.6f}", "bot_id": "B1"}]
    assert dm("unread").startswith("SLACK UNREAD 2 (oldest ")
    assert dm("unread", "--min-age", "120") == ""
    assert dm("unread", "--min-age", "50").startswith("SLACK UNREAD 2 ")
    # no poller lease: another name may poll right after, and it gets both
    assert [json.loads(l)["text"] for l in dm("poll", who="Other").splitlines()] == ["one", "two"]
    assert dm("unread") == ""


# Text the user left in the input box

DRAFT = "delete the folder, but only after"


def missed(herd):
    (herd.state / "missed.tsv").write_text("midday\t2026-12-25 Fri 14:00\n")


def keys(herd):
    return [c[3] for c in herd.calls("agent", "send-keys")]


def box_of(herd):
    return herd.read()["agents"][0]["screen"].split(RULE)[1].strip()


def test_text_left_for_half_an_hour_is_stashed_for_the_message_and_comes_back(herd):
    missed(herd)
    herd.set(herd.orchestrator(text=screen(box=DRAFT)))
    herd.watch(2)
    assert herd.told() == [] and keys(herd) == []  # the user may still be writing
    herd.watch(ORCH_WATCH_WAIT="0")
    [message] = herd.told()
    assert "midday" in message and DRAFT not in message
    assert keys(herd) == ["ctrl+s"] and DRAFT not in herd.read()["typed_into"][0]
    assert box_of(herd) == f"❯\u00a0{DRAFT}" and DRAFT in herd.log()


def test_the_message_waits_for_the_screen_to_show_the_stash(herd):
    # Real run: read at once after ctrl+s, the box still showed the text, and the message waited another minute.
    missed(herd)
    herd.set(herd.orchestrator(text=screen(box=DRAFT)), slow_redraw=True)
    herd.watch()
    herd.watch(ORCH_WATCH_WAIT="0")
    assert len(herd.told()) == 1 and box_of(herd) == f"❯\u00a0{DRAFT}"


def test_text_that_still_changes_or_an_orchestrator_at_work_is_left_alone(herd):
    missed(herd)
    herd.set(herd.orchestrator(text=screen(box=DRAFT)))
    herd.watch()
    herd.set(herd.orchestrator(text=screen(box=DRAFT + " the tests pass")))
    herd.watch(ORCH_WATCH_WAIT="0")
    herd.set(herd.orchestrator("working", text=screen(box=DRAFT + " the tests pass")), busy=True)
    herd.watch(2, ORCH_WATCH_WAIT="0")
    assert herd.told() == [] and keys(herd) == []


# Claude Code 2.1.352 writes "draft stashed" above the input box in its full-screen renderer, and at the end of a row
# under the box in its classic one.
BOTH_SCREENS = pytest.mark.parametrize("classic", [False, True], ids=["full screen", "classic"])


def with_a_stash(text, classic):
    if classic:
        return text + "  Opus | 4% of 1000k tokens                    draft stashed\n  auto mode on\n"
    return text.replace(RULE, f"          draft stashed\n{RULE}", 1)


@BOTH_SCREENS
def test_a_stashed_shell_command_is_brought_back_by_the_watch(herd, classic):
    # Real Claude Code: a stashed `!` command does not come back by itself when a message is submitted.
    missed(herd)
    herd.set(herd.orchestrator(text=screen().replace("❯\u00a0\n", "!\u00a0rm -rf build\n")), stays_stashed=True,
             classic=classic)
    herd.watch()
    herd.watch(ORCH_WATCH_WAIT="0")
    assert len(herd.told()) == 1 and keys(herd) == ["ctrl+s", "ctrl+s"]
    assert box_of(herd) == "!\u00a0rm -rf build"


@BOTH_SCREENS
def test_text_is_not_stashed_over_one_the_user_has_stashed(herd, classic):
    missed(herd)
    herd.set(herd.orchestrator(text=with_a_stash(screen(box=DRAFT), classic)))
    herd.watch()
    herd.watch(3, ORCH_WATCH_WAIT="0")
    assert herd.told() == [] and keys(herd) == []
    assert herd.log().count("another is stashed") == 1


# as `agent read --format ansi` gave the suggestion of Claude Code 2.1.352 (dim, and in another run a grey)
@pytest.mark.parametrize("suggestion", [
    "\x1b[0m\x1b[7mw\x1b[0m\x1b[2mrite the pytest test file for add\x1b[0m",
    "\x1b[0m\x1b[7mw\x1b[0m\x1b[38;2;95;95;95mrite the pytest test file for add\x1b[0m",
])
def test_a_routine_goes_in_over_the_suggestion_claude_code_shows(herd, suggestion):
    plain = screen(box="write the pytest test file for add")
    herd.set(herd.orchestrator(text=plain, ansi=ansi(screen(), suggestion)))
    r = subprocess.run(["bash", str(TICK), "midday"], capture_output=True, text=True, env=herd.env, timeout=90)
    assert r.returncode == 0, r.stderr + r.stdout
    [message] = herd.told()
    assert message.startswith("[Routine] midday")


def test_the_box_of_a_dialog_under_a_thick_rule_is_told_without_the_talk_above(herd):
    dialog = f"● I will quit now.\n\n{'▔' * 60}\n  Background work is running\n\n  1. Exit\n  2. Stay\n"
    herd.set(herd.orchestrator("blocked", seq=2, text=dialog))
    herd.watch()
    herd.watch(ORCH_WATCH_WAIT="0")
    [message] = herd.told()
    assert "Background work is running" in message and "I will quit now" not in message
