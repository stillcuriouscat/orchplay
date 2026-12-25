"""Black-box tests: run the orch CLI with fake herdr/ssh/slack-dm commands on PATH."""
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ORCH = Path(__file__).resolve().parent.parent / "orch" / "orch"

FAKE_CMD = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    fake = os.environ["FAKE_DIR"]
    name = os.path.basename(sys.argv[0])
    args = sys.argv[1:]
    stdin = "" if sys.stdin.isatty() else sys.stdin.read()
    with open(os.path.join(fake, "calls.jsonl"), "a") as f:
        f.write(json.dumps({"cmd": name, "args": args, "stdin": stdin}) + "\\n")
    responses = json.load(open(os.path.join(fake, "responses.json")))
    inner = args[2:] if args[:1] == ["--machine"] else args
    key = name if name != "herdr" else " ".join(inner[:2])
    if key == "agent read" and "--format" in inner:  # the look into the input box before a prompt is typed
        key = "agent read ansi"
    if key == "agent send-keys" and inner[3:] == ["enter"]:
        open(os.path.join(fake, "enter-sent"), "w").close()
    r = responses.get(key, {"result": {}})
    if os.path.exists(os.path.join(fake, "enter-sent")):
        r = responses.get("after_enter", {}).get(key, r)
    if isinstance(r, list):  # successive calls get successive answers; the last one repeats
        counter = os.path.join(fake, "count-" + key.replace(" ", "_"))
        n = int(open(counter).read()) if os.path.exists(counter) else 0
        open(counter, "w").write(str(n + 1))
        r = r[min(n, len(r) - 1)]
    if isinstance(r, dict) and "rc" in r:
        sys.stdout.write(r.get("stdout", "")); sys.exit(r["rc"])
    if isinstance(r, str) and "--lines" in inner:  # like herdr: only the last N rows
        r = "\\n".join(r.split("\\n")[-int(inner[inner.index("--lines") + 1]):])
    sys.stdout.write(r if isinstance(r, str) else json.dumps({"result": r}))
""")


@pytest.fixture
def env(tmp_path):
    fake = tmp_path / "fake"
    bin_dir = fake / "bin"
    bin_dir.mkdir(parents=True)
    for name in ("herdr", "ssh"):
        p = bin_dir / name
        p.write_text(FAKE_CMD)
        p.chmod(0o755)
    (bin_dir / "slack-dm").symlink_to(bin_dir / "herdr")  # any recorder works; it logs under its own name
    home = tmp_path / "home"
    (home / "code/proj").mkdir(parents=True)
    return {"fake": fake, "home": home, "tmp": tmp_path}


def run(env, responses, *args, extra=None, orch=ORCH):
    (env["fake"] / "responses.json").write_text(json.dumps(responses))
    inherited = {k: v for k, v in os.environ.items() if not k.startswith(("ORCH_", "XDG_"))}
    e = {**inherited, "FAKE_DIR": str(env["fake"]), "HOME": str(env["home"]),
         "PATH": f'{env["fake"] / "bin"}:{os.environ["PATH"]}', "ORCH_SLACK_DM": str(env["fake"] / "bin/slack-dm"),
         **(extra or {})}
    return subprocess.run([str(orch), *args], capture_output=True, text=True, env=e)


def fast_clock(env):
    # Advance orch's clock when it sleeps; fake herdr still runs with real time.
    (env["tmp"] / "sitecustomize.py").write_text(textwrap.dedent("""\
        import sys, time
        if sys.argv[0].endswith('/orch'):
            now = [0.0]
            time.monotonic = lambda: now[0]
            time.sleep = lambda seconds: now.__setitem__(0, now[0] + max(seconds, 2))
    """))
    return {"PYTHONPATH": str(env["tmp"])}


def calls(env, cmd="herdr"):
    path = env["fake"] / "calls.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(l) for l in path.read_text().splitlines()]
    return [r for r in rows if r["cmd"] == cmd]


def herdr_verbs(env):
    return [" ".join(c["args"][:2]) for c in calls(env)]


def write_config(env, text):
    conf = env["home"] / ".config/orch/config"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(text)


WORKSPACES = {"workspaces": [{"workspace_id": "w1", "label": "proj-ws"}]}


def test_status_lists_blocked_agents_first(env):
    agents = {"agents": [
        {"pane_id": "w1:p1", "agent": "claude", "agent_status": "idle", "workspace_id": "w1"},
        {"pane_id": "w1:p2", "agent": "omp", "agent_status": "blocked", "workspace_id": "w1",
         "name": "fixer", "terminal_title_stripped": "needs approval"},
    ]}
    r = run(env, {"workspace list": WORKSPACES, "agent list": agents}, "status")
    assert r.returncode == 0, r.stderr
    first, second = r.stdout.splitlines()
    assert first.split()[:3] == ["blocked", "w1:p2", "fixer"]
    assert "proj-ws" in first and "needs approval" in first
    assert second.split()[0] == "idle"


def dispatch_responses(env, workspaces, **extra):
    created = {"root_pane": {"pane_id": "w9:p1"}, "tab": {}, "workspace": {}}
    return {"workspace list": workspaces, "pane list": {"panes": []},
            "tab create": created, "workspace create": created,
            "agent get": [agent_state("idle", 1), agent_state("working", 2)],
            "agent read": "❯\n  Opus 5.5 | proj\n", **extra}  # herdr agent read prints the screen as text


def sent_prompts(env):
    return [c["args"][3] for c in calls(env) if c["args"][:2] == ["agent", "prompt"]]


def test_dispatch_reuses_workspace_of_the_project(env):
    project = str(env["home"] / "code/proj")
    ws = {"workspaces": [{"workspace_id": "w5", "label": "proj", "worktree": {"checkout_path": project}}]}
    r = run(env, dispatch_responses(env, ws), "dispatch", "--project", project, "--name", "fixer",
            "--prompt", "fix the bug")
    assert r.returncode == 0, r.stderr
    verbs = herdr_verbs(env)
    assert "tab create" in verbs and "workspace create" not in verbs
    tab = next(c for c in calls(env) if c["args"][:2] == ["tab", "create"])
    assert tab["args"][tab["args"].index("--workspace") + 1] == "w5"
    prompt = next(c for c in calls(env) if c["args"][:2] == ["agent", "prompt"])
    assert prompt["args"][2] == "fixer"
    assert prompt["args"][3].startswith("fix the bug") and "comes from the orchestrator" in prompt["args"][3]
    assert "Do not change your global agent settings" in prompt["args"][3]
    log = (env["home"] / ".local/state/orchestrator/dispatch.jsonl").read_text().splitlines()
    assert json.loads(log[-1])["name"] == "fixer" and json.loads(log[-1])["pane"] == "w9:p1"


def test_dispatch_footer_comes_from_the_footer_file(env):
    project = str(env["home"] / "code/proj")
    footer = env["tmp"] / "house-rules.txt"
    footer.write_text("House rules: keep it short.\n")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project, "--name", "fixer",
            "--prompt", "x", extra={"ORCH_FOOTER_FILE": str(footer)})
    assert r.returncode == 0, r.stderr
    assert sent_prompts(env) == ["x\n\nHouse rules: keep it short."]


def test_dispatch_returns_only_after_the_agent_picked_up_the_task(env):
    # Regression (real E2E): collect right after dispatch saw the agent still idle
    # because the submitted prompt had not started a turn yet.
    project = str(env["home"] / "code/proj")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project,
            "--name", "fixer", "--prompt", "x")
    assert r.returncode == 0, r.stderr
    verbs = herdr_verbs(env)
    assert verbs[verbs.index("agent prompt") + 1] == "agent get"


def agent_state(status, seq):
    return {"agent": {"agent": "claude", "agent_status": status, "state_change_seq": seq}}


def test_follow_up_prompt_waits_until_the_agent_state_changes(env):
    # Regression (real E2E): after a follow-up the agent still read "done" from its previous
    # turn, so waiting for "done" returned at once and collect printed the old answer.
    resp = {"agent get": [agent_state("done", 5), agent_state("done", 5), agent_state("done", 5),
                          agent_state("working", 9)]}
    r = run(env, resp, "prompt", "fixer", "second task")
    assert r.returncode == 0, r.stderr
    args = [c["args"] for c in calls(env) if c["args"][:2] != ["agent", "read"]]  # not the look into the input box
    assert args[1] == ["agent", "prompt", "fixer", "second task"]
    assert args[0][:2] == ["agent", "get"]  # state read before sending
    assert len([a for a in args if a[:2] == ["agent", "get"]]) == 4  # polled until seq moved


def start_args(env):
    start = next(c for c in calls(env) if c["args"][:2] == ["agent", "start"])
    return start["args"][start["args"].index("--") + 1:]


def test_dispatch_applies_the_configured_claude_defaults(env):
    write_config(env, "ORCH_CLAUDE_MODEL=claude-opus-5-5\nORCH_CLAUDE_EFFORT=max\n")
    project = str(env["home"] / "code/proj")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project,
            "--name", "fixer", "--prompt", "x")
    assert r.returncode == 0, r.stderr
    start = next(c for c in calls(env) if c["args"][:2] == ["agent", "start"])
    assert start["args"][start["args"].index("--kind") + 1] == "claude"
    assert start_args(env) == ["--model", "claude-opus-5-5", "--effort", "max"]


def test_dispatch_without_configured_defaults_leaves_the_model_to_claude(env):
    project = str(env["home"] / "code/proj")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project,
            "--name", "fixer", "--prompt", "x")
    assert r.returncode == 0, r.stderr
    assert start_args(env) == []


def test_dispatch_user_choice_overrides_defaults(env):
    write_config(env, "ORCH_CLAUDE_MODEL=claude-opus-5-5\nORCH_CLAUDE_EFFORT=max\n")
    project = str(env["home"] / "code/proj")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project,
            "--name", "fixer", "--prompt", "x", "--model", "sonnet", "--effort", "high")
    assert r.returncode == 0, r.stderr
    assert start_args(env) == ["--model", "sonnet", "--effort", "high"]


@pytest.mark.parametrize("config,flags,expected", [
    ("ORCH_CLAUDE_MODEL=claude-opus-5-5\n", [], ["--model", "claude-opus-5-5"]),
    ("ORCH_CLAUDE_EFFORT=max\n", [], ["--effort", "max"]),
    ("ORCH_CLAUDE_EFFORT=max\n", ["--model", "sonnet"], ["--model", "sonnet", "--effort", "max"]),
    ("", ["--effort", "low"], ["--effort", "low"]),
])
def test_dispatch_passes_only_the_flags_configured_or_given(env, config, flags, expected):
    write_config(env, config)
    project = str(env["home"] / "code/proj")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project,
            "--name", "fixer", "--prompt", "x", *flags)
    assert r.returncode == 0, r.stderr
    assert start_args(env) == expected


def test_dispatch_other_agents_take_native_flags_only(env):
    project = str(env["home"] / "code/proj")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project,
            "--name", "fixer", "--kind", "omp", "--prompt", "x", "--model", "some-model")
    assert r.returncode != 0 and "--agent-arg" in r.stderr
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project,
            "--name", "fixer2", "--kind", "codex", "--prompt", "x", "--agent-arg=-m", "--agent-arg=gpt-6")
    assert r.returncode == 0, r.stderr
    assert start_args(env) == ["-m", "gpt-6"]


def test_dispatch_creates_workspace_for_new_project(env):
    project = str(env["home"] / "code/proj")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project,
            "--name", "fixer", "--prompt", "x", "--no-footer")
    assert r.returncode == 0, r.stderr
    assert "workspace create" in herdr_verbs(env)
    assert sent_prompts(env) == ["x"]


TRUST_SCREEN = "Quick safety check: Is this a project you created or one you trust?\n❯ No, exit\n  Yes, I trust this folder\n"


def trust_responses(env):
    return dispatch_responses(env, {"workspaces": []},
                              **{"agent start": {"rc": 1}, "agent get": [agent_state("blocked", 1), agent_state("idle", 2),
                                                          agent_state("working", 3)],
                                 "pane read": TRUST_SCREEN})


def test_dispatch_accepts_folder_trust_for_own_project(env):
    project = str(env["home"] / "code/proj")
    r = run(env, trust_responses(env), "dispatch", "--project", project, "--name", "fixer", "--prompt", "x")
    assert r.returncode == 0, r.stderr
    keys = next(c for c in calls(env) if c["args"][:2] == ["agent", "send-keys"])
    assert keys["args"][2:] == ["fixer", "down", "enter"]
    verbs = herdr_verbs(env)
    assert verbs.index("agent send-keys") < verbs.index("agent prompt")


def test_dispatch_refuses_trust_outside_own_code_dir(env):
    project = env["tmp"] / "elsewhere"
    project.mkdir()
    r = run(env, trust_responses(env), "dispatch", "--project", str(project), "--name", "fixer", "--prompt", "x")
    assert r.returncode != 0 and "by hand" in r.stderr
    assert "agent send-keys" not in herdr_verbs(env) and "agent prompt" not in herdr_verbs(env)


@pytest.mark.parametrize("project,accepted", [("src/app", True), ("code/proj", False)])
def test_trusted_dirs_are_configurable(env, project, accepted):
    (env["home"] / project).mkdir(parents=True, exist_ok=True)
    r = run(env, trust_responses(env), "dispatch", "--project", str(env["home"] / project), "--name", "fixer",
            "--prompt", "x", extra={"ORCH_TRUSTED_DIRS": f"~/src:{env['tmp']}/work"})
    assert (r.returncode == 0) == accepted, r.stderr
    assert ("agent send-keys" in herdr_verbs(env)) == accepted


@pytest.mark.parametrize("project,accepted", [("/home/someone/code/proj", True), ("/srv/code/proj", False)])
def test_trust_on_a_machine_takes_tilde_as_any_home(env, project, accepted):
    r = run(env, trust_responses(env), "--machine", "cloud", "dispatch", "--project", project, "--name", "fixer",
            "--prompt", "x")
    assert (r.returncode == 0) == accepted, r.stderr


def input_screen(above, box=""):
    return f"{above}\n────────────\n❯ {box}\n────────────\n  ⏵⏵ auto mode on\n"


def test_prompt_clear_is_confirmed_by_the_empty_screen_as_it_starts_no_turn(env):
    # Real Claude Code: /clear moves neither the status nor state_change_seq.
    resp = {"agent get": agent_state("idle", 7),
            "agent read": [input_screen("● the old answer"), input_screen("Claude Code")]}
    r = run(env, resp, "prompt", "fixer", "/clear", extra=fast_clock(env))
    assert r.returncode == 0, r.stderr
    assert r.stdout == "fixer: task sent\n"
    assert sent_prompts(env) == ["/clear"] and "agent send-keys" not in herdr_verbs(env)


def test_prompt_clear_left_in_the_input_box_gets_enter_and_exits_3_if_it_stays(env):
    resp = {"agent get": agent_state("idle", 7), "agent read": input_screen("● the old answer", "/clear")}
    r = run(env, resp, "prompt", "fixer", "/clear", extra=fast_clock(env))
    assert r.returncode == 3 and "still in the input box" in r.stderr
    assert "agent send-keys" in herdr_verbs(env) and sent_prompts(env) == ["/clear"]


@pytest.mark.parametrize("box", ["❯ delete the folder, but only after", "! rm -rf build"])
def test_prompt_types_nothing_behind_text_that_was_not_sent(env, box):
    resp = {"agent get": agent_state("idle", 7), "agent read ansi": f"● ok\n────────────\n{box}\n────────────\n"}
    r = run(env, resp, "prompt", "fixer", "second task")
    assert r.returncode == 1 and "was not sent" in r.stderr and box[2:] in r.stderr
    assert sent_prompts(env) == [] and "agent send-keys" not in herdr_verbs(env)


CLAUDE_SCREEN = textwrap.dedent("""\
    ● the previous turn's answer
    ❯ this turn's task
    ● Pushed.
      1. did A
      2. verified B

    ✻ Brewed for 3m 5s · done 10:12 a.m.
""") + "\n" * 100 + textwrap.dedent("""\
    ────────────────────────────
    ❯
    ────────────────────────────
      Opus 5.5 | 📁blog | 🔀main
""")

COLLECT_DONE = {"agent wait": {}, "agent get": {"agent": {"agent_status": "done"}}, "agent read": CLAUDE_SCREEN}


def test_collect_prints_summary_above_input_box_and_posts_to_slack(env):
    r = run(env, COLLECT_DONE, "collect", "blog", "--slack")
    assert r.returncode == 0, r.stderr
    assert "=== blog · done" in r.stdout
    assert "2. verified B" in r.stdout and "Brewed" in r.stdout
    assert "Opus 5.5" not in r.stdout and "───" not in r.stdout
    assert "previous turn" not in r.stdout and "this turn's task" not in r.stdout
    slack = calls(env, "slack-dm")
    assert slack and "[blog · done]" in slack[0]["stdin"] and "#orchestrator" in slack[0]["args"]


def test_collect_finds_slack_dm_next_to_its_own_directory(env):
    kit = env["tmp"] / "kit"
    (kit / "orch").mkdir(parents=True)
    shutil.copy(ORCH, kit / "orch/orch")
    (kit / "slack-dm").mkdir()
    (kit / "slack-dm/slack-dm").symlink_to(env["fake"] / "bin/herdr")
    r = run(env, COLLECT_DONE, "collect", "blog", "--slack", orch=kit / "orch/orch", extra={"ORCH_SLACK_DM": ""})
    assert r.returncode == 0, r.stderr
    assert calls(env, "slack-dm")


def test_settings_come_from_the_environment_then_the_config_file(env):
    write_config(env, "# where summaries go\nORCH_SLACK_CHANNEL = '#from-file'\n")
    assert run(env, COLLECT_DONE, "collect", "blog", "--slack").returncode == 0
    assert run(env, COLLECT_DONE, "collect", "blog", "--slack", extra={"ORCH_SLACK_CHANNEL": "#from-env"}).returncode == 0
    channels = [c["args"][c["args"].index("--channel") + 1] for c in calls(env, "slack-dm")]
    assert channels == ["#from-file", "#from-env"]


def test_collect_reads_visible_screen_of_blocked_agent(env):
    resp = {"agent wait": {}, "agent get": {"agent": {"agent_status": "blocked"}}, "agent read": "Allow?\n"}
    r = run(env, resp, "collect", "fixer")
    assert r.returncode == 0, r.stderr
    read = next(c for c in calls(env) if c["args"][:2] == ["agent", "read"])
    assert read["args"][read["args"].index("--source") + 1] == "visible"


# --- agent lifecycle: ctx / retire / --load-handover / --machine ---------------------------

def test_ctx_reads_claude_and_omp_context_usage(env):
    claude = "❯\n  Opus 5.5 | 📁blog | 🔀main  | █░░░░░░░░░ 61% of 1000k tokens\n"
    r = run(env, {"agent read": claude}, "ctx", "blog")
    assert (r.returncode, r.stdout.strip()) == (0, "61"), r.stderr
    omp = " π · ◕ local-model · 📁 ~/code/x · ◫ 3.0%/1M ⟲\n"
    r = run(env, {"agent read": omp}, "ctx", "helper")
    assert (r.returncode, r.stdout.strip()) == (0, "3.0"), r.stderr


def lifecycle_agent(env, status, seq, cwd, kind="claude"):
    return {"agent": {"agent": kind, "agent_status": status, "state_change_seq": seq, "cwd": cwd, "pane_id": "w9:p1"}}


def fresh_handover(project, future=60, name="handoffs/HANDOVER_2026-10-27_11-00-00.md"):
    f = Path(project) / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("# handover")
    t = time.time() + future  # written "during" the run
    os.utime(f, (t, t))
    return f


def test_retire_runs_handoff_verifies_file_then_closes_pane(env):
    project = str(env["home"] / "code/proj")
    f = fresh_handover(project)
    resp = {"agent get": [lifecycle_agent(env, "done", 3, project), lifecycle_agent(env, "working", 4, project),
                          lifecycle_agent(env, "done", 5, project)]}
    r = run(env, resp, "retire", "fixer")
    assert r.returncode == 0, r.stderr
    prompt = next(c for c in calls(env) if c["args"][:2] == ["agent", "prompt"])
    assert prompt["args"][2:4] == ["fixer", "/handoff"]
    assert calls(env)[-1]["args"] == ["pane", "close", "w9:p1"]
    assert str(f) in r.stdout
    row = json.loads((env["home"] / ".local/state/orchestrator/dispatch.jsonl").read_text().splitlines()[-1])
    assert (row["name"], row["retired"]) == ("fixer", True)  # orch-watch does not miss a retired agent


@pytest.mark.xfail(strict=True, reason="bug: orch retire types /handoff behind text the user has not sent")
def test_retire_types_nothing_behind_text_that_was_not_sent(env):
    # Real run: "Create an empty file surprise.txt here, but only if" went in as "... but only if/handoff".
    project = str(env["home"] / "code/proj")
    resp = {"agent get": lifecycle_agent(env, "idle", 3, project),
            "agent read ansi": "● ok\n────────────\n❯ create a file, but only if\n────────────\n"}
    r = run(env, resp, "retire", "fixer")
    assert r.returncode != 0 and "was not sent" in r.stderr
    assert sent_prompts(env) == [] and "pane close" not in herdr_verbs(env)


def test_retire_omp_runs_the_handoff_skill_not_its_builtin(env):
    # Real run: omp's own /handoff compacts the session in place and writes no HANDOVER file.
    project = str(env["home"] / "code/proj")
    fresh_handover(project)
    resp = {"agent get": [lifecycle_agent(env, s, n, project, kind="omp") for s, n in
                          [("done", 3), ("working", 4), ("done", 5)]]}
    r = run(env, resp, "retire", "helper")
    assert r.returncode == 0, r.stderr
    prompt = next(c for c in calls(env) if c["args"][:2] == ["agent", "prompt"])
    assert prompt["args"][2:4] == ["helper", "/skill:handoff"]


def test_dispatch_omp_load_handover_uses_the_skill_command(env):
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []})
    resp["agent get"] = [agent_state("idle", 1), agent_state("working", 2), agent_state("done", 3),
                         agent_state("working", 4)]
    r = run(env, resp, "dispatch", "--project", project, "--name", "helper", "--kind", "omp", "--prompt", "task",
            "--load-handover")
    assert r.returncode == 0, r.stderr
    assert sent_prompts(env)[0] == "/skill:load-handover"


def test_retire_keeps_agent_when_no_new_handover_was_written(env):
    project = str(env["home"] / "code/proj")
    fresh_handover(project, future=-3600)  # an old one only
    resp = {"agent get": [lifecycle_agent(env, "idle", 3, project), lifecycle_agent(env, "done", 5, project)]}
    r = run(env, resp, "retire", "fixer")
    assert r.returncode != 0 and "no new handoff" in r.stderr
    assert "pane close" not in herdr_verbs(env)


def test_retire_stops_when_handoff_waits_for_user_approval(env):
    project = str(env["home"] / "code/proj")
    fresh_handover(project)
    resp = {"agent get": [lifecycle_agent(env, "idle", 3, project), lifecycle_agent(env, "blocked", 5, project)],
            "agent read": "Add this to global memory?\n❯ 1. Yes\n"}
    r = run(env, resp, "retire", "fixer")
    assert r.returncode == 2 and "global memory" in r.stdout
    assert "pane close" not in herdr_verbs(env)


def test_retire_of_an_agent_already_waiting_for_the_user_shows_its_question(env):
    # Real run: the agent stood at a permission prompt; herdr refuses to type into it, and its raw error came out.
    project = str(env["home"] / "code/proj")
    resp = {"agent get": lifecycle_agent(env, "blocked", 3, project),
            "agent prompt": {"rc": 1, "stdout": '{"error":{"code":"agent_blocked"}}'},
            "agent read": "Do you want to proceed?\n❯ 1. Yes\n"}
    r = run(env, resp, "retire", "fixer")
    assert r.returncode == 2, r.stderr
    assert "waiting for the user" in r.stdout and "Do you want to proceed?" in r.stdout
    assert "pane close" not in herdr_verbs(env)


def test_retire_refuses_a_working_agent(env):
    project = str(env["home"] / "code/proj")
    r = run(env, {"agent get": lifecycle_agent(env, "working", 3, project)}, "retire", "fixer")
    assert r.returncode != 0 and "still working" in r.stderr
    assert "agent prompt" not in herdr_verbs(env)


def test_dispatch_load_handover_runs_before_the_task(env):
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []})
    resp["agent get"] = [agent_state("idle", 1), agent_state("working", 2), agent_state("done", 3),
                         agent_state("working", 4)]
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "task", "--load-handover")
    assert r.returncode == 0, r.stderr
    prompts = sent_prompts(env)
    assert prompts[0] == "/load-handover" and prompts[1].startswith("task")
    verbs = herdr_verbs(env)
    first, second = [i for i, v in enumerate(verbs) if v == "agent prompt"]
    assert "agent wait" in verbs[first:second]  # waited for the handover to load


def test_machine_option_is_passed_to_every_herdr_call(env):
    r = run(env, {"workspace list": WORKSPACES, "agent list": {"agents": []}}, "--machine", "cloud", "status")
    assert r.returncode == 0, r.stderr
    assert all(c["args"][:2] == ["--machine", "cloud"] for c in calls(env))


def test_retire_on_machine_checks_handover_over_ssh(env):
    project = "/srv/agents/app"
    resp = {"machine list": json.dumps([{"id": "c1", "label": "cloud", "target": "build-box"}]),
            "agent get": [lifecycle_agent(env, "done", 3, project), lifecycle_agent(env, "done", 5, project)],
            "ssh": f"{project}/handoffs/HANDOVER_2026-10-27_11-00-00.md\n"}
    r = run(env, resp, "--machine", "cloud", "retire", "fixer")
    assert r.returncode == 0, r.stderr
    ssh = calls(env, "ssh")
    assert ssh and "build-box" in ssh[0]["args"] and project in " ".join(ssh[0]["args"])
    assert calls(env)[-1]["args"] == ["--machine", "cloud", "pane", "close", "w9:p1"]


def test_prompt_to_a_working_agent_does_not_wait_or_warn(env):
    # Real run: a follow-up to a busy agent waited 60 s for a state change that never came, then warned,
    # although Claude Code had already taken the message into the running turn.
    r = run(env, {"agent get": agent_state("working", 7)}, "prompt", "fixer", "also do X")
    assert r.returncode == 0 and "warning" not in r.stderr
    assert "while it was working" in r.stdout
    assert len([c for c in calls(env) if c["args"][:2] == ["agent", "get"]]) == 1


def test_load_handover_question_is_dismissed_before_the_task(env):
    # Real run: /load-handover ended with "What next?" (AskUserQuestion); the task prompt then failed
    # with agent_blocked. The task supersedes that question, so dispatch presses Esc and goes on.
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []})
    resp["agent get"] = [agent_state("idle", 1), agent_state("working", 2), agent_state("blocked", 3),
                         agent_state("blocked", 3), agent_state("idle", 4), agent_state("idle", 4),
                         agent_state("working", 5)]
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "task", "--load-handover")
    assert r.returncode == 0, r.stderr
    verbs = herdr_verbs(env)
    esc = next(i for i, c in enumerate(calls(env)) if c["args"][:2] == ["agent", "send-keys"] and "esc" in c["args"])
    last_prompt = max(i for i, v in enumerate(verbs) if v == "agent prompt")
    assert esc < last_prompt


def test_collect_keeps_waiting_while_claude_waits_for_its_background_agents(env):
    # Real run: Herdr reported "done" while Claude showed "Waiting for 1 background agent to finish";
    # collect returned a half-finished turn.
    busy = "● gate passes\n✻ Waiting for 1 background agent to finish\n❯\n"
    final = "❯ task\n● All merged.\n✻ Baked for 3m · done\n❯\n"
    resp = {"agent wait": {}, "agent get": agent_state("done", 9),
            "agent read": [busy, busy, final, final]}
    r = run(env, resp, "collect", "fixer", "--timeout", "30")
    assert r.returncode == 0, r.stderr
    assert "All merged." in r.stdout and "Waiting for" not in r.stdout
    assert len([c for c in calls(env) if c["args"][:2] == ["agent", "wait"]]) >= 2


def test_collect_resumes_a_turn_cut_off_by_a_lost_api_connection(env):
    # Real runs: on a flaky network Claude stopped twice in an hour with "API Error: Connection lost
    # mid-response"; Herdr showed done and collect returned the half-finished turn.
    cut = "❯ task\n● Recording...\n● API Error: Connection lost mid-response. The response above may be incomplete.\n❯\n"
    final = "❯ continue\n● Feature recorded.\n✻ Baked for 3m · done\n❯\n"
    resp = {"agent wait": {}, "agent get": [agent_state("done", 9), agent_state("done", 9), agent_state("working", 10),
                                            agent_state("done", 11)],
            "agent read": [cut, final, final]}
    r = run(env, resp, "collect", "fixer", "--timeout", "30")
    assert r.returncode == 0, r.stderr
    assert "Feature recorded." in r.stdout
    prompts = sent_prompts(env)
    assert len(prompts) == 1 and "Continue the original task" in prompts[0]


def test_collect_gives_up_resuming_after_three_lost_connections(env):
    cut = "❯ x\n● API Error: Connection lost mid-response. The response above may be incomplete.\n❯\n"
    resp = {"agent wait": {}, "agent get": [agent_state("done", n) for n in range(1, 30)], "agent read": cut}
    r = run(env, resp, "collect", "fixer", "--timeout", "30")
    assert "API Error" in r.stdout
    assert len([c for c in calls(env) if c["args"][:2] == ["agent", "prompt"]]) == 3


def test_load_handover_running_as_a_background_agent_is_waited_out(env):
    # Real run: /load-handover ran as a background agent for over 15 minutes; dispatch's fixed 900 s
    # wait timed out, raised, and the task was never sent.
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []})
    resp["agent get"] = [agent_state("idle", 1), agent_state("working", 2), agent_state("working", 2),
                         agent_state("idle", 3), agent_state("idle", 3), agent_state("idle", 3),
                         agent_state("working", 4)]
    resp["agent wait"] = [{"rc": 1, "stdout": ""}, {"result": {}}]
    loading = "❯\n  ● main\n  ◯ load-handover  Reading feature.sh      15m 9s\n"
    resp["agent read"] = [loading, loading, "❯\n  Opus 5.5 | cat\n"]
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "task", "--load-handover")
    assert r.returncode == 0, r.stderr
    prompts = sent_prompts(env)
    assert prompts[0] == "/load-handover" and prompts[-1].startswith("task")
    assert len([c for c in calls(env) if c["args"][:2] == ["agent", "read"]]) >= 3


# --- gaps: status output, dispatch input checks, startup failures, --machine everywhere ------------------------------

def test_status_json_gives_every_field_in_the_same_order_as_the_table(env):
    # The orchestrator agent parses `status --json`; a renamed key or a lost sort breaks its sweep silently.
    agents = {"agents": [
        {"pane_id": "w1:p1", "agent": "claude", "agent_status": "idle", "workspace_id": "w1"},
        {"pane_id": "w2:p1", "agent": "omp", "agent_status": "blocked", "workspace_id": "w2", "name": "fixer",
         "terminal_title_stripped": "needs approval"},
    ]}
    r = run(env, {"workspace list": WORKSPACES, "agent list": agents}, "status", "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [
        {"status": "blocked", "pane": "w2:p1", "name": "fixer", "kind": "omp", "workspace": "w2",
         "title": "needs approval"},
        {"status": "idle", "pane": "w1:p1", "name": "-", "kind": "claude", "workspace": "proj-ws", "title": ""},
    ]


def test_status_orders_blocked_working_done_idle_then_anything_else(env):
    order = ["idle", "something-new", "done", "working", "unknown", "blocked"]
    agents = {"agents": [{"pane_id": f"w1:p{i}", "agent": "claude", "agent_status": s, "workspace_id": "w1"}
                         for i, s in enumerate(order)]}
    r = run(env, {"workspace list": WORKSPACES, "agent list": agents}, "status", "--json")
    assert r.returncode == 0, r.stderr
    assert [row["status"] for row in json.loads(r.stdout)] == [
        "blocked", "working", "done", "idle", "unknown", "something-new"]


def test_a_failing_herdr_call_stops_orch_with_herdrs_message(env):
    r = run(env, {"workspace list": {"rc": 1, "stdout": "cannot reach the herdr server"}}, "status")
    assert r.returncode != 0 and r.stdout == ""
    assert "herdr workspace list failed: cannot reach the herdr server" in r.stderr


def test_a_herdr_error_is_said_in_words_not_in_json(env):
    # What `orch status` gets when Herdr is installed but not open: the first thing a new user may see.
    error = {"id": "cli:workspace:list", "error": {"code": "server_not_running",
                                                   "message": "no herdr server is running; run `herdr` to start it"}}
    r = run(env, {"workspace list": {"rc": 1, "stdout": json.dumps(error)}}, "status")
    assert r.returncode == 1
    assert r.stderr == "herdr workspace list failed: no herdr server is running; run `herdr` to start it\n"


def test_dispatch_sends_the_task_from_a_prompt_file(env):
    project = str(env["home"] / "code/proj")
    task = env["tmp"] / "task.md"
    task.write_text("Fix the login test.\n\nDetails: it fails on names with an apostrophe (') and on $HOME.\n")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project, "--name", "fixer",
            "--prompt-file", str(task), "--no-footer")
    assert r.returncode == 0, r.stderr
    assert sent_prompts(env) == [task.read_text()]
    log = json.loads((env["home"] / ".local/state/orchestrator/dispatch.jsonl").read_text().splitlines()[-1])
    assert log["task"] == "Fix the login test."


def test_dispatch_without_a_task_fails_before_opening_anything(env):
    project = str(env["home"] / "code/proj")
    r = run(env, dispatch_responses(env, {"workspaces": []}), "dispatch", "--project", project, "--name", "fixer")
    assert r.returncode != 0 and "--prompt or --prompt-file" in r.stderr
    assert calls(env) == []


def test_dispatch_on_a_machine_refuses_a_relative_project_before_opening_anything(env):
    r = run(env, dispatch_responses(env, {"workspaces": []}), "--machine", "cloud", "dispatch", "--project",
            "code/proj", "--name", "fixer", "--prompt", "x")
    assert r.returncode != 0 and "absolute path" in r.stderr
    assert calls(env) == []


def test_dispatch_normalizes_the_project_path_and_finds_its_workspace(env):
    # "~/code/../code/proj/" and the workspace's absolute checkout path are the same project; a second workspace for
    # it would split its agents.
    project = str(env["home"] / "code/proj")
    ws = {"workspaces": [{"workspace_id": "w5", "label": "proj", "worktree": {"checkout_path": project}}]}
    r = run(env, dispatch_responses(env, ws), "dispatch", "--project", "~/code/../code/proj/", "--name", "fixer",
            "--prompt", "x")
    assert r.returncode == 0, r.stderr
    tab = next(c for c in calls(env) if c["args"][:2] == ["tab", "create"])
    assert tab["args"][tab["args"].index("--workspace") + 1] == "w5"
    assert tab["args"][tab["args"].index("--cwd") + 1] == project
    log = json.loads((env["home"] / ".local/state/orchestrator/dispatch.jsonl").read_text().splitlines()[-1])
    assert log["project"] == project


def test_dispatch_finds_the_workspace_of_a_pane_already_in_the_project(env):
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": [{"workspace_id": "w3", "label": "misc"}]})
    resp["pane list"] = {"panes": [{"pane_id": "w2:p1", "workspace_id": "w2", "cwd": "/elsewhere"},
                                   {"pane_id": "w7:p1", "workspace_id": "w7", "cwd": project}]}
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "x")
    assert r.returncode == 0, r.stderr
    verbs = herdr_verbs(env)
    assert "tab create" in verbs and "workspace create" not in verbs
    tab = next(c for c in calls(env) if c["args"][:2] == ["tab", "create"])
    assert tab["args"][tab["args"].index("--workspace") + 1] == "w7"


def test_dispatch_stops_when_the_agent_does_not_start(env):
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []}, **{
        "agent start": {"rc": 1, "stdout": "claude: command not found"}, "agent get": agent_state("unknown", 1)})
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "x")
    assert r.returncode != 0 and "agent start failed: claude: command not found" in r.stderr
    assert "agent prompt" not in herdr_verbs(env) and "agent send-keys" not in herdr_verbs(env)
    assert not (env["home"] / ".local/state/orchestrator/dispatch.jsonl").exists()


def test_dispatch_never_answers_a_startup_question_other_than_folder_trust(env):
    # Pressing down+enter on an arbitrary prompt would approve whatever it asks, inside a trusted project too.
    project = str(env["home"] / "code/proj")
    resp = trust_responses(env)
    resp["pane read"] = "Allow Bash(rm -rf build)?\n❯ 1. Yes\n  2. No\n"
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "x")
    assert r.returncode != 0 and "something other than folder trust" in r.stderr
    assert "agent send-keys" not in herdr_verbs(env) and "agent prompt" not in herdr_verbs(env)


def test_dispatch_answers_folder_trust_only_for_claude(env):
    # The keys that accept Claude's trust question mean something else in another agent.
    project = str(env["home"] / "code/proj")
    r = run(env, trust_responses(env), "dispatch", "--project", project, "--name", "helper", "--kind", "omp",
            "--prompt", "x")
    assert r.returncode != 0 and "by hand" in r.stderr
    assert "agent send-keys" not in herdr_verbs(env) and "agent prompt" not in herdr_verbs(env)


def test_dispatch_load_handover_for_codex_stops_before_sending_anything(env):
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []})
    # Never read when dispatch stops in time; scripted so that a dispatch that goes on finishes quickly instead.
    resp["agent get"] = [agent_state("idle", 1), agent_state("working", 2), agent_state("idle", 3),
                         agent_state("idle", 3), agent_state("idle", 3), agent_state("working", 4)]
    r = run(env, resp, "dispatch", "--project", project, "--name", "cx", "--kind", "codex", "--prompt", "x",
            "--load-handover")
    assert r.returncode != 0 and "no known way to run the load-handover skill in codex" in r.stderr
    assert "agent prompt" not in herdr_verbs(env)


def test_dispatch_on_a_machine_runs_every_herdr_call_there_and_logs_it(env):
    # agent start and agent wait are run apart from the other herdr calls; one without --machine would start the
    # agent on this machine instead.
    resp = dispatch_responses(env, {"workspaces": []})
    resp["agent get"] = [agent_state("idle", 1), agent_state("working", 2), agent_state("done", 3),
                         agent_state("working", 4)]
    r = run(env, resp, "--machine", "cloud", "dispatch", "--project", "/home/someone/code/proj", "--name", "fixer",
            "--prompt", "first line\nsecond line", "--load-handover")
    assert r.returncode == 0, r.stderr
    verbs = [" ".join(c["args"][2:4]) for c in calls(env)]
    assert "agent start" in verbs and "agent wait" in verbs
    assert all(c["args"][:2] == ["--machine", "cloud"] for c in calls(env)), [c["args"] for c in calls(env)]
    log = json.loads((env["home"] / ".local/state/orchestrator/dispatch.jsonl").read_text().splitlines()[-1])
    assert (log["machine"], log["project"], log["task"]) == ("cloud", "/home/someone/code/proj", "first line")


def test_collect_on_a_machine_waits_and_reads_there(env):
    r = run(env, COLLECT_DONE, "--machine", "cloud", "collect", "blog")
    assert r.returncode == 0 and "2. verified B" in r.stdout, r.stderr
    assert {" ".join(c["args"][2:4]) for c in calls(env)} >= {"agent wait", "agent read"}
    assert all(c["args"][:2] == ["--machine", "cloud"] for c in calls(env))


def test_collect_prints_every_agent_in_the_order_given(env):
    r = run(env, COLLECT_DONE, "collect", "alpha", "beta", "gamma", "--lines", "2")
    assert r.returncode == 0, r.stderr
    heads = [l for l in r.stdout.splitlines() if l.startswith("=== ")]
    assert heads == ["=== alpha · done", "=== beta · done", "=== gamma · done"]
    waited = {c["args"][2] for c in calls(env) if c["args"][:2] == ["agent", "wait"]}
    assert waited == {"alpha", "beta", "gamma"}
    body = r.stdout.split("=== beta")[0].splitlines()[1:]
    assert [l for l in body if l] == ["  2. verified B", "✻ Brewed for 3m 5s · done 10:12 a.m."]  # --lines 2


def test_collect_fails_when_the_slack_post_fails(env):
    # The orchestrator reports through collect --slack; a lost report must not look like a sent one.
    (env["fake"] / "bin/slack-dm").unlink()
    (env["fake"] / "bin/slack-dm").write_text("#!/bin/sh\necho 'channel_not_found' >&2\nexit 1\n")
    (env["fake"] / "bin/slack-dm").chmod(0o755)
    r = run(env, COLLECT_DONE, "collect", "blog", "--slack")
    assert r.returncode != 0


def test_ctx_fails_when_the_screen_shows_no_context_usage(env):
    r = run(env, {"agent read": "❯\n  some other status line\n"}, "ctx", "blog")
    assert r.returncode != 0 and r.stdout == "" and "no context usage on blog's screen" in r.stderr
    assert "status line" in r.stderr  # a stock Claude Code shows none: say what orch looks for


def test_prompt_exits_3_when_the_agent_has_not_taken_the_task_after_60_seconds(env):
    r = run(env, {"agent get": agent_state("idle", 4)}, "prompt", "fixer", "anyone there?",
            extra=fast_clock(env))
    assert r.returncode == 3, r.stderr
    assert r.stdout == ""
    assert "typed" in r.stderr and "not in the input box" in r.stderr, r.stderr
    assert "herdr agent read fixer" in r.stderr and "again only if there is no trace of it" in r.stderr, r.stderr
    gets = [c for c in calls(env) if c["args"][:2] == ["agent", "get"]]
    assert len(gets) > 20  # polled the whole minute, every 0.5 s


INPUT_EMPTY = "────────────────────────────\n❯\n────────────────────────────\n"


def input_with(text):
    return f"────────────────────────────\n❯ {text}\n────────────────────────────\n"


def enter_keys(env):
    return [c for c in calls(env) if c["args"][:2] == ["agent", "send-keys"]]


def test_prompt_presses_enter_once_for_text_left_in_claudes_input_box(env):
    text = "Please fix the login issue"
    resp = {"agent get": agent_state("idle", 4), "agent read": input_with(text),
            "after_enter": {"agent get": agent_state("working", 5), "agent read": INPUT_EMPTY}}
    r = run(env, resp, "prompt", "fixer", text, extra=fast_clock(env))
    assert (r.returncode, r.stdout) == (0, "fixer: task sent\n"), r.stderr
    assert sent_prompts(env) == [text]
    assert [c["args"] for c in enter_keys(env)] == [["agent", "send-keys", "fixer", "enter"]]


def test_dispatch_exits_3_if_the_text_stays_in_the_input_box(env):
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []}, **{
        "agent get": agent_state("idle", 4), "agent read": input_with("Fix the login issue")})
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "Fix the login issue",
            "--no-footer", extra=fast_clock(env))
    assert r.returncode == 3 and r.stdout == "", (r.stdout, r.stderr)
    assert "still in the input box" in r.stderr and "Press Enter in that pane" in r.stderr, r.stderr
    assert "Do not send it again" in r.stderr, r.stderr
    assert sent_prompts(env) == ["Fix the login issue"]
    assert "pane close" not in herdr_verbs(env) and "agent stop" not in herdr_verbs(env)


def test_dispatch_records_an_agent_when_the_task_was_not_confirmed(env):
    project = str(env["home"] / "code/proj")
    state = env["tmp"] / "state"
    resp = dispatch_responses(env, {"workspaces": []}, **{
        "agent get": agent_state("idle", 4), "agent read": input_with("Fix the login issue")})
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "Fix the login issue",
            "--no-footer", extra={**fast_clock(env), "ORCH_STATE_DIR": str(state)})
    assert r.returncode == 3 and r.stdout == "", (r.stdout, r.stderr)
    rows = (state / "dispatch.jsonl").read_text().splitlines()
    assert [(row["name"], row["pane"]) for row in map(json.loads, rows)] == [("fixer", "w9:p1")]


def test_prompt_does_not_press_enter_when_state_moves_and_input_is_empty(env):
    resp = {"agent get": [agent_state("idle", 4), agent_state("working", 5)], "agent read": INPUT_EMPTY}
    r = run(env, resp, "prompt", "fixer", "Fix the login issue", extra=fast_clock(env))
    assert (r.returncode, r.stdout) == (0, "fixer: task sent\n"), r.stderr
    assert enter_keys(env) == []


def test_prompt_does_not_press_a_key_at_a_permission_box(env):
    resp = {"agent get": [agent_state("idle", 4), agent_state("blocked", 5)],
            "agent read": "Allow this action?\n❯ Yes\n  No\n"}
    r = run(env, resp, "prompt", "fixer", "Fix the login issue", extra=fast_clock(env))
    assert r.returncode == 3, r.stderr
    assert sent_prompts(env) == ["Fix the login issue"] and enter_keys(env) == []


def test_prompt_recognizes_folded_pasted_text(env):
    text = "First line\nSecond line\nThird line\nFourth line"
    resp = {"agent get": agent_state("idle", 4),
            "agent read": input_with("[Pasted text #1 +30 lines]"),
            "after_enter": {"agent get": agent_state("working", 5), "agent read": INPUT_EMPTY}}
    r = run(env, resp, "prompt", "fixer", text, extra=fast_clock(env))
    assert (r.returncode, r.stdout) == (0, "fixer: task sent\n"), r.stderr
    assert sent_prompts(env) == [text] and len(enter_keys(env)) == 1


def test_prompt_is_not_reported_sent_while_the_text_is_still_in_the_box_though_the_state_moved(env):
    text = "Please fix the login issue"
    resp = {"agent get": [agent_state("done", 4), agent_state("idle", 5)], "agent read": input_with(text),
            "after_enter": {"agent get": agent_state("working", 6), "agent read": INPUT_EMPTY}}
    r = run(env, resp, "prompt", "fixer", text, extra=fast_clock(env))
    assert (r.returncode, r.stdout) == (0, "fixer: task sent\n"), r.stderr
    assert sent_prompts(env) == [text] and len(enter_keys(env)) == 1


def test_dispatch_says_the_task_was_not_sent_when_load_handover_was_not_taken(env):
    # Real run without the skill linked: Claude printed "Unknown command: /load-handover" and its state never moved.
    # The task itself was never typed, so the caller must not read "task was typed".
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []}, **{
        "agent get": agent_state("idle", 4), "agent read": "Unknown command: /load-handover\n" + INPUT_EMPTY})
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "Fix the login issue",
            "--load-handover", "--no-footer", extra=fast_clock(env))
    assert sent_prompts(env) == ["/load-handover"]
    assert r.returncode != 0 and r.stdout == "", (r.stdout, r.stderr)
    assert "/load-handover" in r.stderr and "task was typed" not in r.stderr, r.stderr


def test_prompt_presses_enter_when_the_input_box_shows_the_session_name(env):
    # Claude Code 2.1.345 after /rename: the session's name is drawn into the rule above the input box.
    text = "Please fix the login issue"
    box = f"──────────────────────────── my-session ─\n❯ {text}\n────────────────────────────\n"
    resp = {"agent get": agent_state("idle", 4), "agent read": box,
            "after_enter": {"agent get": agent_state("working", 5), "agent read": INPUT_EMPTY}}
    r = run(env, resp, "prompt", "fixer", text, extra=fast_clock(env))
    assert (r.returncode, r.stdout) == (0, "fixer: task sent\n"), r.stderr
    assert sent_prompts(env) == [text] and len(enter_keys(env)) == 1


def test_dispatch_exits_3_and_records_the_agent_when_herdr_fails_after_the_task_was_typed(env):
    # Exit 1 with herdr's error reads as "nothing was sent", and the task gets dispatched twice.
    project = str(env["home"] / "code/proj")
    state = env["tmp"] / "state"
    resp = dispatch_responses(env, {"workspaces": []}, **{
        "agent get": [agent_state("idle", 4), {"rc": 1, "stdout": "connection reset"}]})
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "Fix the login issue",
            "--no-footer", extra={**fast_clock(env), "ORCH_STATE_DIR": str(state)})
    assert r.returncode == 3 and "typed" in r.stderr, r.stderr
    assert json.loads((state / "dispatch.jsonl").read_text())["name"] == "fixer"


def test_dispatch_says_delivered_when_load_handover_is_still_running_after_the_wait(env):
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []}, **{
        "agent get": [agent_state("idle", 1), agent_state("working", 2)]})
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "Fix the login issue",
            "--load-handover", "--no-footer", extra=fast_clock(env))
    assert r.returncode == 0, r.stderr
    assert r.stdout == "fixer (claude) in w9:p1: delivered while it was working\n"
    assert "sending the task now anyway" in r.stderr, r.stderr


def test_retire_on_an_unknown_machine_says_so_without_a_traceback(env):
    project = "/srv/agents/app"
    resp = {"machine list": json.dumps([{"id": "c1", "label": "cloud", "target": "build-box"}]),
            "agent get": [lifecycle_agent(env, "done", 3, project), lifecycle_agent(env, "done", 5, project)]}
    r = run(env, resp, "--machine", "nosuch", "retire", "fixer")
    assert r.returncode != 0 and r.stdout == ""
    assert "Traceback" not in r.stderr, r.stderr
    assert "nosuch" in r.stderr and "herdr machine list" in r.stderr, r.stderr
    assert calls(env, "ssh") == []
    assert "pane close" not in [" ".join(c["args"][2:4]) for c in calls(env)]


def test_trust_on_a_machine_is_not_fooled_by_dot_dot(env):
    r = run(env, trust_responses(env), "--machine", "cloud", "dispatch", "--project",
            "/home/someone/code/../../../srv/other", "--name", "fixer", "--prompt", "x")
    assert r.returncode != 0 and "by hand" in r.stderr
    assert "agent send-keys" not in herdr_verbs(env)


@pytest.mark.parametrize("project,accepted,cwd", [
    # A '..' part is never trusted, and goes to herdr as typed: only the host knows whether it undoes a symlink.
    ("/home/someone/code/proj/../../../srv/other", False, "/home/someone/code/proj/../../../srv/other"),
    ("/home/someone/code/proj/../../other", False, "/home/someone/code/proj/../../other"),
    ("/home/someone/code/..", False, "/home/someone/code/.."),
    ("/home/someone/code/proj/..", False, "/home/someone/code/proj/.."),
    ("/home/someone/x/../code/proj", False, "/home/someone/x/../code/proj"),
    ("/srv/../home/someone/code/proj", False, "/srv/../home/someone/code/proj"),
    # '.', doubled and trailing slashes are dropped before the check.
    ("/home/someone/code/.", False, "/home/someone/code"),
    ("/home/someone/code/./proj/", True, "/home/someone/code/proj"),
    ("/home/someone/code//proj", True, "/home/someone/code/proj"),
])
def test_trust_on_a_machine_never_trusts_dot_dot_and_drops_other_dot_parts(env, project, accepted, cwd):
    r = run(env, trust_responses(env), "--machine", "cloud", "dispatch", "--project", project, "--name", "fixer",
            "--prompt", "x")
    assert (r.returncode == 0) == accepted, r.stderr
    if not accepted:
        assert "by hand" in r.stderr
    assert (["agent", "send-keys"] in [c["args"][2:4] for c in calls(env)]) == accepted  # args start with --machine
    creates = [c["args"] for c in calls(env) if c["args"][2:4] in (["tab", "create"], ["workspace", "create"])]
    assert creates and all(a[a.index("--cwd") + 1] == cwd for a in creates), creates


def test_trust_on_this_machine_is_not_fooled_by_dot_dot(env):
    project = str(env["home"] / "code/proj/../../elsewhere")
    (env["home"] / "elsewhere").mkdir(exist_ok=True)
    r = run(env, trust_responses(env), "dispatch", "--project", project, "--name", "fixer", "--prompt", "x")
    assert r.returncode != 0 and "by hand" in r.stderr
    assert "agent send-keys" not in herdr_verbs(env)


# --- bug hunt: bugs found by a review pass, reproduced and fixed; each test states the correct behaviour ----------

def test_collect_reads_a_screen_whose_first_line_is_json(env):
    # An agent that printed JSON (a slack-dm poll, an API answer) has it at the top of its screen.
    screen = '{"ts": "2000.1", "text": "1.A"}\n❯ task\n● Answered 1.A.\n✻ Baked for 1m · done\n❯\n'
    resp = {"agent wait": {}, "agent get": agent_state("done", 9), "agent read": screen}
    r = run(env, resp, "collect", "fixer", "--timeout", "30")
    assert r.returncode == 0, r.stderr
    assert "Answered 1.A." in r.stdout


def failing_slack_dm(env):
    (env["fake"] / "bin/slack-dm").unlink()
    (env["fake"] / "bin/slack-dm").write_text("#!/bin/sh\ncat >/dev/null\necho 'chat.postMessage: channel_not_found' >&2\n"
                                              "exit 1\n")
    (env["fake"] / "bin/slack-dm").chmod(0o755)


def test_collect_slack_failure_says_why_the_post_failed(env):
    failing_slack_dm(env)
    r = run(env, COLLECT_DONE, "collect", "blog", "--slack")
    assert r.returncode != 0
    assert "channel_not_found" in r.stderr and "Traceback" not in r.stderr


def test_collect_slack_failure_still_prints_every_summary(env):
    failing_slack_dm(env)
    r = run(env, COLLECT_DONE, "collect", "alpha", "beta", "--slack")
    assert r.returncode != 0
    heads = [l for l in r.stdout.splitlines() if l.startswith("=== ")]
    assert heads == ["=== alpha · done", "=== beta · done"], r.stdout


def test_collect_with_one_unknown_agent_still_prints_the_others(env):
    # herdr knows no agent "typo"; every other call goes to the recorder (moved, under its own name).
    (env["fake"] / "recorder").mkdir()
    herdr = env["fake"] / "bin/herdr"
    herdr.rename(env["fake"] / "recorder/herdr")
    herdr.write_text('#!/bin/bash\nif [[ "$1 $2 $3" == "agent get typo" ]]; then echo "no agent named typo" >&2; '
                     f'exit 1; fi\nexec {env["fake"] / "recorder/herdr"} "$@"\n')
    herdr.chmod(0o755)
    r = run(env, COLLECT_DONE, "collect", "blog", "typo")
    assert "=== blog · done" in r.stdout and "2. verified B" in r.stdout, (r.stdout, r.stderr)
    assert "typo" in r.stderr


def test_retire_does_not_take_a_handover_written_before_it_started(env):
    # E.g. `orch retire a; orch retire b` for two agents in one project: b's /handoff writes nothing, a's file is 3 s old.
    project = str(env["home"] / "code/proj")
    fresh_handover(project, future=-3)
    resp = {"agent get": [lifecycle_agent(env, "idle", 3, project), lifecycle_agent(env, "done", 5, project)]}
    r = run(env, resp, "retire", "fixer")
    assert r.returncode != 0 and "no new handoff" in r.stderr
    assert "pane close" not in herdr_verbs(env)


def test_retire_does_not_close_an_agent_that_is_still_working(env):
    # /handoff writes the file first and goes on (commits, cleans up); the docs say retire only closes settled agents.
    project = str(env["home"] / "code/proj")
    fresh_handover(project)
    resp = {"agent get": [lifecycle_agent(env, "done", 3, project), lifecycle_agent(env, "working", 4, project)]}
    r = run(env, resp, "retire", "fixer", "--timeout", "1")
    assert r.returncode != 0
    assert "pane close" not in herdr_verbs(env)


def test_dispatch_reports_why_the_agent_did_not_start(env):
    project = str(env["home"] / "code/proj")
    resp = dispatch_responses(env, {"workspaces": []}, **{
        "agent start": {"rc": 1, "stdout": "claude: command not found"},
        "agent get": {"rc": 1, "stdout": "no agent named fixer"}})
    r = run(env, resp, "dispatch", "--project", project, "--name", "fixer", "--prompt", "x")
    assert r.returncode != 0 and "claude: command not found" in r.stderr, r.stderr


def test_dispatch_on_a_machine_finds_the_workspace_despite_a_trailing_slash(env):
    project = "/home/someone/code/proj"
    ws = {"workspaces": [{"workspace_id": "w5", "label": "proj", "worktree": {"checkout_path": project}}]}
    r = run(env, dispatch_responses(env, ws), "--machine", "cloud", "dispatch", "--project", project + "/",
            "--name", "fixer", "--prompt", "x")
    assert r.returncode == 0, r.stderr
    verbs = [" ".join(c["args"][2:4]) for c in calls(env)]
    assert "tab create" in verbs and "workspace create" not in verbs


# --- shell quoting: values that reach a shell, here or on the --machine host ---------------------------------------

REMOTE_SHELL_SSH = textwrap.dedent("""\
    #!/bin/sh
    # Like the real ssh: the last argument is one command line for the remote user's login shell (here: sh).
    for last; do :; done
    exec sh -c "$last"
""")


@pytest.mark.parametrize("dirname", ["my proj", "it's $(cd; touch pwned)", "a;cd;touch pwned;b", "`cd;touch pwned`"])
def test_retire_on_machine_finds_the_handover_of_a_project_with_shell_characters(env, dirname):
    # The project path from herdr went into the ssh command line as is: a space split it into two find roots, and
    # $(...), ; or backquotes in it ran on the remote host.
    project = env["tmp"] / "srv" / dirname
    f = fresh_handover(project)
    (env["fake"] / "bin/ssh").write_text(REMOTE_SHELL_SSH)
    resp = {"machine list": json.dumps([{"id": "c1", "label": "cloud", "target": "build-box"}]),
            "agent get": [lifecycle_agent(env, "done", 3, str(project)),
                          lifecycle_agent(env, "done", 5, str(project))]}
    r = run(env, resp, "--machine", "cloud", "retire", "fixer")
    assert not (env["home"] / "pwned").exists(), "the project path ran as a command on the remote host"
    assert r.returncode == 0, r.stderr
    assert f"handoff: {f}" in r.stdout
    assert calls(env)[-1]["args"] == ["--machine", "cloud", "pane", "close", "w9:p1"]


# --- concurrency: two orch runs at once, against a fake herdr that keeps state -----------------------------------

# Remembers workspaces, panes and agents in herd.json, so what one orch run creates the next one sees, and can take
# its time over a verb ("delay": {"workspace create": 1}) so that two runs overlap. It logs to calls.jsonl like the
# recorder. Its agents: "agent prompt" moves state_change_seq on and shows the agent's "after_prompt" screen.
STATEFUL_HERDR = textwrap.dedent("""\
    #!/usr/bin/env python3
    import fcntl, json, os, sys, time
    fake = os.environ["FAKE_DIR"]
    args = sys.argv[1:]
    inner = args[2:] if args[:1] == ["--machine"] else args
    verb = " ".join(inner[:2])
    path = os.path.join(fake, "herd.json")

    def opt(name):
        return inner[inner.index(name) + 1]

    def locked(change, log=False):
        with open(path + ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if log:
                with open(os.path.join(fake, "calls.jsonl"), "a") as f:
                    f.write(json.dumps({"cmd": "herdr", "args": args, "stdin": ""}) + "\\n")
            state = json.load(open(path))
            out = change(state)
            json.dump(state, open(path, "w"))
            return state, out

    state, _ = locked(lambda s: None, log=True)
    time.sleep(state.get("delay", {}).get(verb, 0))  # outside the lock: the other run goes on meanwhile

    def new_pane(s, wid):
        pane = {"pane_id": f"{wid}:p{len(s['panes']) + 1}", "workspace_id": wid, "cwd": opt("--cwd")}
        s["panes"].append(pane)
        return pane

    def answer(s):
        if verb == "workspace list":
            return {"workspaces": s["workspaces"]}
        if verb == "pane list":
            return {"panes": s["panes"]}
        if verb == "workspace create":
            ws = {"workspace_id": f"w{len(s['workspaces']) + 1}", "label": opt("--label")}
            s["workspaces"].append(ws)
            return {"workspace": ws, "tab": {}, "root_pane": new_pane(s, ws["workspace_id"])}
        if verb == "tab create":
            return {"tab": {}, "root_pane": new_pane(s, opt("--workspace"))}
        if verb == "agent start":
            s["agents"][inner[2]] = {"agent_status": "idle", "state_change_seq": 1, "screen": "❯\\n",
                                     "started_here": True}
            return {}
        agent = s["agents"].get(inner[2]) if len(inner) > 2 else None
        if verb == "agent prompt":
            agent["state_change_seq"] += 1
            if agent.get("started_here"):
                agent["agent_status"] = "working"
                agent["screen"] = "────────────────────────────\\n❯\\n────────────────────────────\\n"
            else:
                agent["screen"] = agent.get("after_prompt", agent["screen"])
            return {}
        if verb == "agent get":
            return {"agent": {k: agent[k] for k in ("agent_status", "state_change_seq")}}
        if verb == "agent read":
            return agent["screen"]
        return {}

    if verb == "agent read":  # the screen as it was when the read began, like a slow terminal read
        out = answer(state)
    else:
        _, out = locked(answer)
    sys.stdout.write(out if isinstance(out, str) else json.dumps({"result": out}))
""")


@pytest.fixture
def herd(env):
    """env, with STATEFUL_HERDR as herdr; herd(state) writes its starting state and returns a function that reads
    the current one."""
    p = env["fake"] / "bin/herdr"
    (env["fake"] / "bin/slack-dm").unlink()
    (env["fake"] / "bin/slack-dm").symlink_to(env["fake"] / "bin/ssh")  # keep the recorder for slack-dm
    p.write_text(STATEFUL_HERDR)

    def start(state):
        path = env["fake"] / "herd.json"
        path.write_text(json.dumps({"workspaces": [], "panes": [], "agents": {}, **state}))
        return lambda: json.loads(path.read_text())
    return start


def run_at_once(env, *commands):
    """Each command (a list of orch arguments) as its own orch process, all started together."""
    (env["fake"] / "responses.json").write_text("{}")
    inherited = {k: v for k, v in os.environ.items() if not k.startswith(("ORCH_", "XDG_"))}
    e = {**inherited, "FAKE_DIR": str(env["fake"]), "HOME": str(env["home"]),
         "PATH": f'{env["fake"] / "bin"}:{os.environ["PATH"]}', "ORCH_SLACK_DM": str(env["fake"] / "bin/slack-dm")}
    procs = [subprocess.Popen([str(ORCH), *c], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=e)
             for c in commands]
    return [(p.wait(timeout=120), p.stdout.read(), p.stderr.read()) for p in procs]


def test_two_dispatches_at_once_to_a_new_project_share_one_workspace(env, herd):
    # The orchestrator dispatches a coder and a tester for the same new project in parallel. Each looked for the
    # project's workspace, found none, and created one: two workspaces for one project, and the next dispatch picks
    # either.
    project = str(env["home"] / "code/proj")
    herd_state = herd({"delay": {"workspace create": 1}})
    results = run_at_once(env, *[["dispatch", "--project", project, "--name", n, "--prompt", "x", "--no-footer"]
                                 for n in ("coder", "tester")])
    assert all(rc == 0 for rc, _, _ in results), results
    state = herd_state()
    assert len(state["workspaces"]) == 1, state["workspaces"]
    assert {p["workspace_id"] for p in state["panes"]} == {state["workspaces"][0]["workspace_id"]}
    assert set(state["agents"]) == {"coder", "tester"}


def test_two_collects_of_one_agent_send_continue_once_after_a_lost_connection(env, herd):
    # The orchestrator's routine collects an agent while the orchestrator itself, or a second routine, collects it too.
    # Both saw the turn cut off by "API Error: Connection lost" and both typed "continue": the agent got two resume
    # prompts and ran the rest of the task twice.
    cut = "❯ task\n● Recording...\n● API Error: Connection lost mid-response. The response above may be incomplete.\n❯\n"
    final = "❯ continue\n● Feature recorded.\n✻ Baked for 3m · done\n❯\n"
    herd_state = herd({"delay": {"agent read": 1},
                       "agents": {"fixer": {"agent_status": "done", "state_change_seq": 9, "screen": cut,
                                            "after_prompt": final}}})
    results = run_at_once(env, ["collect", "fixer", "--timeout", "30"], ["collect", "fixer", "--timeout", "30"])
    assert all(rc == 0 for rc, _, _ in results), results
    assert all("Feature recorded." in out for _, out, _ in results), results
    prompts = sent_prompts(env)
    assert len(prompts) == 1 and "Continue the original task" in prompts[0], prompts
    assert herd_state()["agents"]["fixer"]["state_change_seq"] == 10


def test_an_empty_trusted_dirs_setting_still_trusts_the_default(env):
    # Documented in the README: like every orch setting, an empty value counts as unset, so ORCH_TRUSTED_DIRS= keeps
    # the default ~/code. Pinned here so a change to it is a deliberate one.
    project = str(env["home"] / "code/proj")
    r = run(env, trust_responses(env), "dispatch", "--project", project, "--name", "fixer", "--prompt", "x",
            extra={"ORCH_TRUSTED_DIRS": ""})
    assert r.returncode == 0, r.stderr
    assert "agent send-keys" in herdr_verbs(env)


# --- setup problems a new user meets first ------------------------------------------------------------------------

def test_without_herdr_on_path_orch_says_so_without_a_traceback(env):
    # The README's first orch step is `orch status`; with no herdr installed it ended in a Python traceback.
    (env["fake"] / "bin/herdr").unlink()
    pybin = env["tmp"] / "pybin"  # python3 is found whichever directory it lives in (/usr/local/bin in the Docker image)
    pybin.mkdir()
    (pybin / "python3").symlink_to(sys.executable)
    r = run(env, {}, "status", extra={"PATH": f'{env["fake"] / "bin"}:{pybin}:/usr/bin:/bin'})
    assert r.returncode == 1
    assert "herdr not found on PATH" in r.stderr and "Traceback" not in r.stderr
    assert "desktop app" in r.stderr  # it has no `herdr` command, so whoever installed it lands here


def test_dispatch_with_a_missing_prompt_file_names_the_file(env):
    r = run(env, {}, "dispatch", "--project", str(env["home"] / "code/proj"), "--name", "fixer",
            "--prompt-file", str(env["tmp"] / "no-task.md"))
    assert r.returncode == 1
    assert "no-task.md: No such file or directory" in r.stderr and "Traceback" not in r.stderr
    assert calls(env) == []


def test_help_describes_every_command(env):
    r = run(env, {}, "--help")
    assert r.returncode == 0
    for cmd in ("status", "dispatch", "prompt", "collect", "ctx", "retire"):
        assert any(line.split()[:1] == [cmd] and len(line.split()) > 1 for line in r.stdout.splitlines()), cmd


def test_git_runs_only_commands_that_read(env):
    # The orchestrator looks at its projects with this one: an allow rule can name `orch git`, but no rule can let
    # `git -C <any project> log` through without also letting other git commands through.
    (env["fake"] / "bin/git").symlink_to(env["fake"] / "bin/herdr")  # any recorder works; it logs under its own name
    r = run(env, {"git": "4f2a1c0 Fix the login test\n"}, "git", "~/code/proj", "log", "--oneline", "-5")
    assert (r.returncode, r.stdout) == (0, "4f2a1c0 Fix the login test\n"), r.stderr
    project = str(env["home"] / "code/proj")
    assert [c["args"] for c in calls(env, "git")] == [["--no-pager", "-C", project, "log", "--oneline", "-5"]]
    for refused in (["push"], ["commit", "-m", "log"], ["-c", "alias.log=!true", "log"], [], ["diff", "--output=f"],
                    ["log", "--output", "f"]):
        r = run(env, {}, "git", project, *refused)
        assert r.returncode != 0 and "log, status, diff, show" in r.stderr, refused
    assert len(calls(env, "git")) == 1
