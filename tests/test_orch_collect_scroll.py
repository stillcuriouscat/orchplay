"""`herdr agent read --source recent-unwrapped` (what `orch collect` reads) can catch Claude Code as a new turn begins
and leave its view scrolled up: `N new messages (ctrl+End) ↓` or `Jump to bottom (ctrl+End) ↓` sits above the input
box. From then on every read, history or visible, shows the older part, and collect printed the previous answer.
Now, when that line is on the visible screen and the agent is idle or done, collect sends ctrl+End once and reads
again. A working or blocked agent, and a pane somebody is looking at, never get a key.

Black-box: the orch CLI with a fake herdr that keeps the view's state: while scrolled, both reads show the older
turn (and the visible screen has the marker line) until ctrl+End arrives."""
import json
import os
import subprocess
import textwrap
import unicodedata

import pytest

from test_orch import CLAUDE_SCREEN, ORCH, env  # noqa: F401

MARKER = "42 new messages (ctrl+End) ↓"
LATEST = "Found the cause: the disk is full"  # the newest turn
OLDER = "Pushed."  # the turn before it, all that a scrolled view shows (CLAUDE_SCREEN)
INPUT_BOX = "─" * 40 + "\n❯ \n" + "─" * 40 + "\n  Opus 5.5 | 📁app | 🔀main\n"
AT_BOTTOM = textwrap.dedent(f"""\
    ● Pushed.
    ❯ why does the build fail?
    ● {LATEST}.
      1. /var is at 100 %
      2. old build caches take 40 GB

    ✻ Crunched for 17m 2s · done 1:40 p.m.

""") + INPUT_BOX
SCROLLED = AT_BOTTOM.replace(INPUT_BOX, " " * 64 + MARKER + "\n\n" + INPUT_BOX)
JUMP = SCROLLED.replace(MARKER, "Jump to bottom (ctrl+End) ↓")
CTRL_END = "\x1b[1;5F"


def with_diff_panel(screen):
    """As Claude Code 2.1.357 draws a wide screen after an edit: a diff panel to the right of the transcript, above the
    input box. Its border is at one screen column; a Chinese character takes two."""
    panel = ["                                        ✕", "1 file changed     /diff to close  source: Current ▾",
             "no commits yet — showing staged and new files", "", "calc.py", "─" * 40, "New file not yet staged."]
    rows = screen.split("\n")
    above = rows.index("─" * 40)
    for i in range(above):
        cells = sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in rows[i])
        rows[i] += " " * (96 - cells) + "│" + (panel[i] if i < len(panel) else "")
    return "\n".join(rows)


# Claude Code 2.1.357 writes the key in lower case.
JUMP_NEW = JUMP.replace("ctrl+End", "ctrl+end")

FAKE_HERDR = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    fake = os.environ["FAKE_DIR"]
    args = sys.argv[1:]
    path = os.path.join(fake, "view.json")
    view = json.load(open(path))
    with open(os.path.join(fake, "calls.jsonl"), "a") as f:
        f.write(json.dumps({"args": args}) + "\\n")
    verb = " ".join(args[:2])
    if verb == "agent get":
        gets = os.path.join(fake, "gets")
        n = int(open(gets).read()) if os.path.exists(gets) else 0
        open(gets, "w").write(str(n + 1))
        status = view["status"] if n == 0 else view["status_later"]
        print(json.dumps({"result": {"agent": {"agent": "claude", "agent_status": status, "state_change_seq": 7,
                                               "pane_id": "w1:p1", "focused": view["focused"]}}}))
    elif verb == "agent read":
        source = args[args.index("--source") + 1]
        if source == "visible":
            screen = view["visible_scrolled"] if view["scrolled"] else view["visible_bottom"]
        else:
            screen = view["history_older"] if view["scrolled"] else view["history_bottom"]
        rows = int(args[args.index("--lines") + 1])  # like herdr: only the last N rows
        sys.stdout.write("\\n".join(screen.split("\\n")[-rows:]))
    elif verb == "pane send-text":
        if args[3] == view["ctrl_end"] and not view["stuck"]:
            view["scrolled"] = False
            json.dump(view, open(path, "w"))
        print(json.dumps({"result": {"type": "text_sent"}}))
    else:
        print(json.dumps({"result": {}}))
""")


def collect(env, *, status="done", scrolled=True, visible_scrolled=SCROLLED, visible_bottom=AT_BOTTOM,
            history_bottom=AT_BOTTOM, history_older=CLAUDE_SCREEN, stuck=False, focused=False, status_later=None):
    bin_dir = env["fake"] / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    herdr = bin_dir / "herdr"
    herdr.write_text(FAKE_HERDR)
    herdr.chmod(0o755)
    (env["fake"] / "view.json").write_text(json.dumps({
        "status": status, "status_later": status_later or status, "scrolled": scrolled, "stuck": stuck,
        "focused": focused, "ctrl_end": CTRL_END, "visible_scrolled": visible_scrolled,
        "visible_bottom": visible_bottom, "history_bottom": history_bottom, "history_older": history_older}))
    e = {**os.environ, "FAKE_DIR": str(env["fake"]), "HOME": str(env["home"]),
         "PATH": f'{bin_dir}:{os.environ["PATH"]}'}
    return subprocess.run([str(ORCH), "collect", "fixer", "--timeout", "30", "--lines", "60"],
                          capture_output=True, text=True, env=e, timeout=90)


def sent_keys(env):
    rows = [json.loads(line)["args"] for line in (env["fake"] / "calls.jsonl").read_text().splitlines()]
    return [r for r in rows if r[:2] in (["pane", "send-text"], ["agent", "send-keys"])]


@pytest.mark.parametrize("status", ["idle", "done"])
@pytest.mark.parametrize("visible", [SCROLLED, JUMP, JUMP_NEW, with_diff_panel(JUMP_NEW)],
                         ids=["N new messages", "Jump to bottom", "lower-case key", "beside the diff panel"])
def test_a_scrolled_up_idle_or_finished_agent_is_brought_back_and_read_again(env, visible, status):
    r = collect(env, status=status, visible_scrolled=visible)
    assert r.returncode == 0, r.stderr
    assert LATEST in r.stdout and OLDER not in r.stdout, r.stdout
    assert sent_keys(env) == [["pane", "send-text", "w1:p1", CTRL_END]]


def test_an_agent_at_the_bottom_gets_no_key(env):
    r = collect(env, scrolled=False)
    assert r.returncode == 0 and LATEST in r.stdout, (r.stdout, r.stderr)
    assert sent_keys(env) == []


@pytest.mark.parametrize("status", ["working", "blocked"])
def test_a_working_or_blocked_agent_gets_no_key(env, status):
    # A working agent may be reading its own transcript; a blocked one would take the key as an answer to its box.
    r = collect(env, status=status)
    assert r.returncode == 0, r.stderr
    assert sent_keys(env) == []


def test_a_view_that_stays_scrolled_gets_one_key_and_the_summary_says_it_may_be_old(env):
    r = collect(env, stuck=True)
    assert r.returncode == 0, r.stderr
    assert len(sent_keys(env)) == 1  # one try, not a loop
    assert OLDER in r.stdout and "ctrl+End did not bring it back" in r.stdout, r.stdout


def test_a_pane_somebody_is_looking_at_gets_no_key_and_the_summary_says_so(env):
    # The person may have scrolled up on purpose, to read.
    r = collect(env, focused=True)
    assert r.returncode == 0, r.stderr
    assert sent_keys(env) == []
    assert "you are looking at this pane" in r.stdout, r.stdout


def test_an_agent_that_started_working_after_the_read_gets_no_key(env):
    # The status is asked again right before the key: ctrl+End must never reach a working agent.
    r = collect(env, status="done", status_later="working")
    assert r.returncode == 0, r.stderr
    assert sent_keys(env) == []
    assert "may be old" in r.stdout, r.stdout


def test_a_reply_row_that_ends_like_the_marker_is_no_scrolled_view(env):
    # Only the row right above the input box counts; an answer that quotes the words does not.
    quoted = AT_BOTTOM.replace("  2. old", "  Press ctrl+End when you see Jump to bottom (ctrl+End) ↓\n  2. old", 1)
    assert quoted != AT_BOTTOM
    r = collect(env, scrolled=False, visible_bottom=quoted, history_bottom=quoted)
    assert r.returncode == 0, r.stderr
    assert sent_keys(env) == []
    assert "may be old" not in r.stdout, r.stdout


def test_the_diff_panel_is_not_part_of_the_summary(env):
    # It went into what `collect --slack` posted: a border on every row, and the panel's own text.
    screen = with_diff_panel(AT_BOTTOM.replace("  2. old", "  │ 目录 │ size │\n  2. old", 1))
    r = collect(env, scrolled=False, visible_bottom=screen, history_bottom=screen)
    assert r.returncode == 0, r.stderr
    assert r.stdout == (f"=== fixer · done\n● {LATEST}.\n  1. /var is at 100 %\n  │ 目录 │ size │\n"
                        "  2. old build caches take 40 GB\n✻ Crunched for 17m 2s · done 1:40 p.m.\n\n")
