"""Black-box tests: run orch-refresh the way cron does, with the real orch next to it and a fake herdr (and
notify-send) in ~/.local/bin. The fake is an orchestrator that keeps state: it writes the files each step should
write, and /clear empties its screen without a new state, as Claude Code does."""
import datetime
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REFRESH = Path(__file__).resolve().parent.parent / "orchestrator" / "bin" / "orch-refresh"

FAKE_HERDR = textwrap.dedent(r"""
    #!/usr/bin/env python3
    import fcntl, json, os, re, sys
    fake = os.environ["FAKE_DIR"]
    conf = json.load(open(fake + "/conf.json"))
    state = json.load(open(fake + "/state.json"))
    project = fake + "/guide"
    BOX = "\n────────────\n❯ \n────────────\n  ⏵⏵ auto mode on\n"
    args = sys.argv[1:]

    def save():
        json.dump(state, open(fake + "/state.json", "w"))

    def watch_may_run():
        # what orch-watch, which cron starts every minute, does first: take its lock or leave
        try:
            fcntl.flock(open(os.environ["HOME"] + "/.local/state/orchestrator/watch.lock", "w"),
                        fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    if args[:2] == ["agent", "get"]:
        status = state["status"]
        # Only orch-refresh's own looks count as time passing, not those orch makes while it sends.
        if b"orch-refresh" in open(f"/proc/{os.getppid()}/cmdline", "rb").read():
            state["looks"] += 1
            if state["box"]:                  # a permission question; it came up after the message was taken
                status = "blocked"
            if conf["busy"] == -1 or state["looks"] <= conf["busy"]:
                status = "working"
                open(fake + "/watch.jsonl", "a").write(json.dumps(["busy", watch_may_run()]) + "\n")
            if state["user_talks"] == 1:      # the look right after /handoff settled: still free
                state["user_talks"] = 2
            elif state["user_talks"] == 2:    # the next one: the user is talking with it
                state["user_talks"], status = 0, "working"
                state["completion"] += 1
        save()
        print(json.dumps({"result": {"agent": {"agent": "claude", "agent_status": status, "cwd": project,
              "state_change_seq": state["seq"], "completion_seq": state["completion"], "pane_id": "w1:p1"}}}))
    elif args[:2] == ["agent", "send-keys"] and args[3] == "esc":
        state["box"] = False
        state["completion"] += 1
        with open(fake + "/sent.jsonl", "a") as f:
            f.write(json.dumps([args[2], "esc"]) + "\n")
        save()
    elif args[:2] == ["agent", "read"]:
        sys.stdout.write(state["screen"])
    elif args[:2] == ["agent", "prompt"]:
        text = args[3]
        open(fake + "/watch.jsonl", "a").write(json.dumps([text.split(" (")[0], watch_may_run()]) + "\n")
        with open(fake + "/sent.jsonl", "a") as f:
            f.write(json.dumps([args[2], text]) + "\n")
        if text == "/clear":
            if conf["clears"]:
                state["screen"] = "Claude Code" + BOX
        else:
            state["seq"] += 1
            state["completion"] += 1
            state["status"] = "done"
            state["screen"] = f"❯ {text[:40]}\n● ok" + BOX
            report = re.search(r"reflect/[\d-]+\.md", text)
            if conf["box"] and conf["box"] == ("reflect" if report else text):
                state["box"] = True
            if report and conf["reflects"] and not state["box"]:
                os.makedirs(project + "/reflect", exist_ok=True)
                open(f"{project}/{report.group()}", "w").write("## 1. A script for the report\n")
            if text == "/handoff" and conf["hands_off"]:
                state["handoffs"] += 1
                os.makedirs(project + "/handoffs", exist_ok=True)
                open(f"{project}/handoffs/HANDOVER_{state['handoffs']}.md", "w").write("# Handoff\n")
                if conf["user_talks"] and state["handoffs"] == 1:
                    state["user_talks"] = 1
        save()
""").lstrip()

NOTIFY = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys, time
    with open(os.environ["FAKE_DIR"] + "/notified.jsonl", "a") as f:
        f.write(json.dumps(sys.argv[1:]) + "\\n")
    time.sleep(600 if os.environ.get("NOTIFY_HANGS") else 0)
""")


@pytest.fixture
def refresh(tmp_path):
    home, fake = tmp_path / "home", tmp_path / "fake"
    bin_dir = home / ".local/bin"
    bin_dir.mkdir(parents=True)
    (fake / "guide/handoffs").mkdir(parents=True)
    for name, body in (("herdr", FAKE_HERDR), ("notify-send", NOTIFY)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    # orch-refresh's clock moves when it sleeps, so that waiting until a time of day takes no real time.
    (tmp_path / "sitecustomize.py").write_text(textwrap.dedent("""\
        import sys, time
        if sys.argv[0].endswith('/orch-refresh'):
            now = [0.0]
            time.monotonic = lambda: now[0]
            time.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
    """))

    def run(busy=0, hands_off=True, reflects=True, clears=True, user_talks=False, box=None, draft="", **env):
        (fake / "conf.json").write_text(json.dumps({"busy": busy, "hands_off": hands_off, "reflects": reflects,
                                                    "clears": clears, "user_talks": user_talks,
                                                    "box": box}))
        (fake / "state.json").write_text(json.dumps({"status": "idle", "seq": 1, "completion": 1, "looks": 0,
                                                     "handoffs": 0, "user_talks": 0, "box": False,
                                                     "screen": "● Good night.\n────────────\n"
                                                               f"❯ {draft}\n────────────\n"}))
        until = datetime.datetime.now() + datetime.timedelta(minutes=2)
        r = subprocess.run([str(REFRESH)], capture_output=True, text=True, timeout=120,
                           env={"HOME": str(home), "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "FAKE_DIR": str(fake),
                                "PYTHONPATH": str(tmp_path), "ORCH_REFRESH_UNTIL": f"{until:%H:%M}", **env})

        def rows(name):
            path = fake / name
            return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []
        log = home / ".local/state/orchestrator/tick.log"
        r.messages = rows("sent.jsonl")
        r.sent = [text.split(" (")[0] for _, text in r.messages]
        r.notified = rows("notified.jsonl")
        r.watch = rows("watch.jsonl")
        r.log = log.read_text() if log.exists() else ""
        r.guide = fake / "guide"
        return r
    return run


FULL = ["[Routine] reflect", "/handoff", "/clear", "/load-handover", "[Routine] resume"]


def test_reflect_handoff_clear_load_in_that_order(refresh):
    r = refresh()
    assert r.returncode == 0, r.stderr + r.log
    assert r.sent == FULL
    assert {agent for agent, _ in r.messages} == {"orchestrator"}
    report = f"reflect/{datetime.date.today():%Y-%m-%d}.md"
    assert report in r.messages[0][1] and (r.guide / report).is_file()
    assert "refresh: done" in r.log and "STOPPED" not in r.log
    assert r.notified == []


def test_a_busy_orchestrator_is_waited_for(refresh):
    r = refresh(busy=5, ORCH_AGENT="boss")
    assert r.returncode == 0, r.stderr + r.log
    assert r.sent == FULL and {agent for agent, _ in r.messages} == {"boss"}


def test_orch_watch_says_nothing_during_the_steps_but_still_works_while_the_refresh_waits(refresh):
    # What orch-watch tells the orchestrator between /handoff and /clear would be cleared with the rest, and nobody
    # would hear that an agent was done. While it is only busy, perhaps until the morning, it must hear it.
    r = refresh(busy=3)
    assert r.returncode == 0, r.stderr + r.log
    # The first look holds the lock for a moment, so that nothing gets in between the look and the first step.
    assert r.watch == [["busy", False], ["busy", True], ["busy", True]] + [[step, False] for step in FULL]


def test_an_orchestrator_that_stays_busy_keeps_its_context(refresh):
    r = refresh(busy=-1)
    assert r.returncode == 1
    assert r.sent == []  # nothing was typed into it
    assert "STOPPED" in r.log and "still busy" in r.log


def test_text_the_user_was_still_typing_is_not_sent(refresh):
    # Real run: "delete the handoffs folder in ~/code/app, but only after" went in with the reflect routine, and the
    # orchestrator deleted the folder.
    r = refresh(draft="delete the folder, but only after")
    assert r.sent == []
    assert "STOPPED" in r.log and "was not sent" in r.log and "delete the folder, but only after" in r.log


def test_after_the_load_it_is_told_to_answer_the_user_again(refresh):
    # Real run: /load-handover ends with "stop and wait", and the user's next answer on Slack got no reply.
    [*_, resume] = [text for _, text in refresh().messages]
    assert "when the user writes, at any hour" in resume and "answer on Slack" in resume
    assert "The user does not see this screen" in resume  # real run: a question written only there is never read
    assert "in the language the user writes in" in resume  # real run: reports in English after /clear


def test_without_a_new_handoff_nothing_is_cleared(refresh):
    r = refresh(hands_off=False)
    assert r.returncode == 1
    assert r.sent == ["[Routine] reflect", "/handoff"]
    assert "STOPPED" in r.log and "NOT cleared" in r.log
    assert r.notified and "NOT cleared" in r.notified[0][-1]


def test_a_missing_reflection_does_not_stop_the_refresh(refresh):
    r = refresh(reflects=False)
    assert r.returncode == 0, r.stderr + r.log
    assert r.sent == FULL
    assert "no reflect/" in r.log


def test_talk_after_the_handoff_gets_into_a_new_handoff_before_the_clear(refresh):
    r = refresh(user_talks=True)
    assert r.returncode == 0, r.stderr + r.log
    assert r.sent == ["[Routine] reflect", "/handoff", "/handoff", "/clear", "/load-handover", "[Routine] resume"]


def test_a_desktop_that_does_not_answer_holds_nothing_up(refresh):
    # notify-send can wait for minutes on a machine with nobody logged in; orch-refresh has orch-watch's lock then.
    r = refresh(hands_off=False, NOTIFY_HANGS="1")
    assert r.returncode == 1 and "NOT cleared" in r.log


def test_a_clear_that_did_not_happen_is_reported(refresh):
    # Takes orch's real 60 seconds: the conversation stays on the screen.
    r = refresh(clears=False)
    assert r.returncode == 1
    assert r.sent == ["[Routine] reflect", "/handoff", "/clear"]
    assert "STOPPED" in r.log and r.notified


def test_a_permission_question_nobody_answers_is_refused_and_the_refresh_goes_on(refresh):
    # Real run: at night the reflection wrote a shell command of its own, and the question waited for the morning.
    r = refresh(box="reflect")
    assert r.returncode == 0, r.stderr + r.log
    assert r.sent == ["[Routine] reflect", "esc", "/handoff", "/clear", "/load-handover", "[Routine] resume"]
    assert "Esc" in r.log


def test_a_refused_question_during_load_handover_is_reported(refresh):
    r = refresh(box="/load-handover")
    assert r.returncode == 1
    assert r.sent == FULL[:4] + ["esc", "[Routine] resume"]
    assert "STOPPED" in r.log and r.notified
