"""The docs say what the tools do: every command, flag, link, setting and sample in them is checked here against
the real CLIs (their --help, and runs against the fake Slack and fake herdr of the other test files)."""
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from test_orch import FAKE_CMD, calls, env, fresh_handover, lifecycle_agent, run  # noqa: F401 (env is a fixture)
from test_slack_dm import FakeSlack

ROOT = Path(__file__).resolve().parent.parent
ORCH = ROOT / "orch" / "orch"
SLACK_DM = ROOT / "slack-dm" / "slack-dm"
README = ROOT / "README.md"
DOCS = [README, ROOT / "docs/testing.md", ROOT / "docs/troubleshooting.md", ROOT / "orch/SKILL.md",
        ROOT / "slack-dm/SKILL.md", ROOT / "orchestrator/CLAUDE.template.md"]
# Flags the docs name that belong to other programs (docker, ssh, herdr, grep, Claude Code), not to orchplay.
OTHER_PROGRAMS_FLAGS = {"--network", "--cap-drop", "--read-only", "--source", "--line-buffered", "--model",
                        "--effort", "--lines", "--json", "--timeout", "--version", "--oneline", "--short",
                        "--continue"}


def text(path):
    return path.read_text()


def code_lines(doc):
    """The lines inside ``` blocks."""
    out, inside = [], False
    for line in doc.splitlines():
        if line.lstrip().startswith("```"):
            inside = not inside
        elif inside:
            out.append(line)
    return out


def inline_spans(doc):
    return re.findall(r"(?<!`)`([^`\n]+)`(?!`)", doc)


def invocations(doc, var, name):
    """What follows each `$var ` or installed path in a code block, or `name ` at the start of an inline code span."""
    found = []
    for line in code_lines(doc):
        found += [re.sub(r"<<'END'$|\\$", "", line[m.end():])
                  for m in re.finditer(rf"\${var} |^ *~/\.claude/skills/{name}/{name} ", line)]
    found += [s[len(name) + 1:] for s in inline_spans(doc) if s.startswith(f"{name} ")]
    return found


def parse(rest, value_opts):
    """(command, flags) of one documented call. Brackets of optional parts are dropped, comments too."""
    words = shlex.split(rest.replace("[", " ").replace("]", " ").replace("|", " | "), comments=True)
    words = words[:words.index("|")] if "|" in words else words
    flags = [w.split("=")[0] for w in words if w.startswith("--")]
    command, i = None, 0
    while i < len(words):
        if words[i] in value_opts:
            i += 2
        elif words[i].startswith("--"):
            i += 1
        else:
            command = words[i]
            break
    if command == "git":
        flags = []  # git's own
    if command and (command.startswith("<") or command == "..."):
        command = None  # a placeholder such as "<any of the above>"
    return command, flags


def help_text(*args):
    r = subprocess.run([str(args[0]), *args[1:]], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout


def orch_cli():
    """{command: set of its flags} from orch --help, and the global flags."""
    top = help_text(ORCH, "--help")
    commands = re.search(r"\{([a-z,]+)\}", top).group(1).split(",")
    flags = {c: set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", help_text(ORCH, c, "--help"))) - {"--help"}
             for c in commands}
    return flags, set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", top)) - {"--help"}


def slack_dm_cli():
    """{command: flags} from slack-dm --help: each usage line is a documented call."""
    usage = help_text(SLACK_DM, "--help")
    commands = {}
    for line in usage.splitlines():
        line = line.strip()
        if line.startswith("slack-dm "):
            cmd, flags = parse(line[len("slack-dm "):].split("  ")[0], {"--channel", "--as"})
            commands.setdefault(cmd, set()).update(flags)
    return commands


def test_every_orch_command_and_flag_in_the_docs_exists():
    flags, global_flags = orch_cli()
    problems = []
    for doc in DOCS:
        for rest in invocations(text(doc), "O", "orch") + invocations(text(doc), "O", "orch/orch"):
            cmd, used = parse(rest, {"--machine"})
            for cmd in cmd.split("/") if cmd else []:  # "orch dispatch/prompt" names two
                if cmd not in flags:
                    problems.append(f"{doc.name}: orch {cmd} is not a command ({rest.strip()})")
                    continue
                problems += [f"{doc.name}: orch {cmd} has no {f} ({rest.strip()})"
                             for f in used if f not in flags[cmd] | global_flags]
    assert not problems, "\n".join(problems)


def test_every_slack_dm_command_and_flag_in_the_docs_exists():
    commands = slack_dm_cli()
    known = set().union(*commands.values())
    problems = []
    for doc in DOCS:
        for rest in invocations(text(doc), "S", "slack-dm"):
            cmd, used = parse(rest, {"--channel", "--as"})
            if cmd is None:
                continue
            if cmd not in commands:
                problems.append(f"{doc.name}: slack-dm {cmd} is not a command ({rest.strip()})")
                continue
            problems += [f"{doc.name}: slack-dm {cmd} has no {f} ({rest.strip()})" for f in used if f not in known]
    assert not problems, "\n".join(problems)


def test_every_flag_named_anywhere_in_the_docs_exists():
    # Also flags in prose, e.g. "retire --timeout" or "watch --interval" in the troubleshooting table.
    flags, global_flags = orch_cli()
    ours = set().union(*flags.values(), global_flags, *slack_dm_cli().values(), {"--help"})
    problems = []
    for doc in DOCS:
        # Not a value such as --agent-arg=--omp-flag: that is the agent's own flag.
        for f in set(re.findall(r"(?<![\w=-])--[a-z][a-z-]*", text(doc))):
            if f not in ours | OTHER_PROGRAMS_FLAGS:
                problems.append(f"{doc.name}: {f}")
    assert not problems, "flags no CLI here has:\n" + "\n".join(sorted(problems))


def test_every_orch_command_and_flag_is_documented():
    flags, global_flags = orch_cli()
    docs = text(README) + text(ROOT / "orch/SKILL.md")
    missing = [f"orch {c}" for c in flags if not re.search(rf"\$O {c}\b|orch {c}\b", docs)]
    missing += [f"orch {c} {f}" for c, fs in flags.items() for f in fs if f not in docs]
    missing += [f"orch {f}" for f in global_flags if f not in docs]
    assert not missing, "not in the README or orch/SKILL.md: " + ", ".join(missing)


def test_every_slack_dm_command_and_flag_is_documented():
    commands = slack_dm_cli()
    for doc in (README, ROOT / "slack-dm/SKILL.md"):
        body = text(doc)
        missing = [c for c in commands if f"$S {c}" not in body and f"slack-dm {c}" not in body
                   and not re.search(rf"\$S [^\n]*\b{c}\b", body)]
        missing += [f for fs in commands.values() for f in fs if f not in body]
        assert not missing, f"not in {doc.relative_to(ROOT)}: {', '.join(missing)}"


def slug(heading):
    """GitHub's anchor for a heading."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def test_every_relative_link_in_the_docs_points_to_something_that_exists():
    problems = []
    for doc in DOCS + [ROOT / "orchestrator/crontab.example"]:
        for target in re.findall(r"\]\(([^)\s]+)\)", text(doc)):
            if re.match(r"[a-z]+:", target):
                continue
            path, _, anchor = target.partition("#")
            dest = (doc.parent / path).resolve() if path else doc
            if not dest.exists():
                problems.append(f"{doc.name}: {target} (no such file)")
            elif anchor:
                headings = [slug(l.lstrip("#")) for l in text(dest).splitlines() if l.startswith("#")]
                if anchor not in headings:
                    problems.append(f"{doc.name}: {target} (no such heading)")
    assert not problems, "\n".join(problems)


def test_every_setting_in_the_readme_is_read_by_a_script_and_every_setting_read_is_in_the_readme():
    scripts = "".join(text(ROOT / p) for p in ("slack-dm/slack-dm", "slack-dm/slack_dm.py", "orch/orch",
                                               "orchestrator/bin/orch-tick", "orchestrator/bin/orch-refresh",
                                               "orchestrator/bin/orch-watch"))
    tests = "".join(text(p) for p in (ROOT / "tests").glob("test_*.py"))
    named = set(re.findall(r"\b(?:SLACK_DM|ORCH)_[A-Z_]*[A-Z]\b", text(README)))
    read = set(re.findall(r"\b(?:SLACK_DM|ORCH)_[A-Z_]*[A-Z]\b", scripts))
    assert sorted(n for n in named if n not in scripts and n not in tests) == []
    assert sorted(read - named) == []


def test_testing_md_names_only_tests_that_exist():
    defined = set(re.findall(r"^def (test_\w+)", "".join(text(p) for p in (ROOT / "tests").glob("test_*.py")), re.M))
    files = {p.stem for p in (ROOT / "tests").glob("test_*.py")}
    named = set(re.findall(r"\btest_\w+", text(ROOT / "docs/testing.md"))) - files
    assert sorted(named - defined) == []


def test_crontab_example_matches_the_routines_table_and_its_script_exists():
    lines = [l.split() for l in text(ROOT / "orchestrator/crontab.example").splitlines()
             if l.strip() and not l.startswith("#")]
    assert lines
    watch = [l for l in lines if l[-1].endswith("/orch-watch")]
    assert [l[:5] for l in watch] == [["*"] * 5]  # every minute
    assert os.access(watch[0][5].replace("/path/to/checkout", str(ROOT)), os.X_OK)
    lines.remove(watch[0])
    cron = set()
    for minute, hour, _dom, _month, dow, script, *routine in lines:
        path = Path(script.replace("/path/to/checkout", str(ROOT)))
        assert path.is_file() and os.access(path, os.X_OK), script
        if path.name == "orch-refresh":  # sends `reflect` itself, every day; the table says so
            assert dow == "*" and not routine
            routine = ["reflect"]
        else:
            assert path.name == "orch-tick" and dow == "1-5" and len(routine) == 1  # the table says Mon-Fri
        cron.add((f"{int(hour):02}:{int(minute):02}", routine[0]))
    table = set(re.findall(r"^\| (\d\d:\d\d) \| `([\w-]+)` \|", text(ROOT / "orchestrator/CLAUDE.template.md"), re.M))
    assert cron == table
    assert "/path/to/checkout" in text(README)  # the README tells what to replace it with


def test_the_orchestrators_settings_let_its_guides_commands_run_and_refuse_the_rest():
    # Without these rules, or with a command written another way (`S=...; $S post`), Claude Code asks for permission in
    # its Manual mode; at 14:00 or at night nobody answers, and everything stops there.
    settings = json.loads(text(ROOT / "orchestrator/settings.json"))
    allowed = [re.fullmatch(r"Bash\((.*) \*\)", rule).group(1) for rule in settings["permissions"]["allow"]
               if rule.startswith("Bash(")]
    blocks = re.findall(r"```bash\n(.*?)```", text(ROOT / "orchestrator/CLAUDE.template.md"), re.S)
    commands = [line.strip() for block in blocks for line in re.sub(r"(<<'END'\n).*?\n\s*END\n", r"\1", block,
                                                                     flags=re.S).splitlines()]
    commands = [c for c in commands if c]
    assert len(commands) >= 10
    assert [c for c in commands if not c.startswith(tuple(f"{a} " for a in allowed))] == []
    assert all((ROOT / a.replace("~/.claude/skills/", "")).is_file() for a in allowed if a.startswith("~"))
    # Of herdr only the reads: with send-keys the orchestrator could answer an agent's box for the user.
    assert sorted(a for a in allowed if "herdr" in a) == ["herdr --machine * agent read", "herdr agent read"]
    [group] = settings["hooks"]["PermissionRequest"]
    hook = ROOT / group["hooks"][0]["command"].replace("~/.claude/skills/", "")
    out = json.loads(subprocess.run([str(hook)], capture_output=True, text=True, check=True).stdout)
    assert out["hookSpecificOutput"]["hookEventName"] == "PermissionRequest"
    assert out["hookSpecificOutput"]["decision"]["behavior"] == "deny"


def test_the_orchestrator_guide_works_as_copied():
    # The README says to copy the template and start: a `<placeholder>` left in it would reach the agent as is.
    assert re.findall(r"[`']<[^<>\n]*>[`' )]", text(ROOT / "orchestrator/CLAUDE.template.md")) == []


def test_readme_command_that_installs_the_routines_works_as_written(tmp_path):
    step5 = text(README).split("5. Install the routines", 1)[1].split("```bash\n", 1)[1].split("```", 1)[0]
    home, bin_dir, table = tmp_path / "home", tmp_path / "bin", tmp_path / "crontab"
    (home / "code").mkdir(parents=True)
    (home / "code/orchplay").symlink_to(ROOT)
    bin_dir.mkdir()
    (bin_dir / "crontab").write_text(f'#!/bin/sh\nif [ "$1" = -l ]; then cat {table}; else cat > {table}.new && '
                                     f'mv {table}.new {table}; fi\n')
    (bin_dir / "crontab").chmod(0o755)
    table.write_text("0 3 * * * /usr/bin/true\n")  # what the user already had stays
    r = subprocess.run(["bash", "-c", step5], capture_output=True, text=True, timeout=30,
                       env={"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    lines = [l for l in table.read_text().splitlines() if l and not l.startswith("#")]
    assert lines[0] == "0 3 * * * /usr/bin/true" and len(lines) == 6
    bin_path = f"{home}/code/orchplay/orchestrator/bin"
    assert [l.split()[5] for l in lines[1:]] == ([f"{bin_path}/orch-refresh"] + [f"{bin_path}/orch-tick"] * 3
                                                 + [f"{bin_path}/orch-watch"])


def bash_block_after(doc, heading):
    """The first ```bash block after the line `heading`."""
    rest = doc.split("\n" + heading + "\n", 1)[1]
    return rest.split("```bash\n", 1)[1].split("```", 1)[0]


def test_readme_install_store_and_try_it_work_as_written(tmp_path):
    # A new user's first ten minutes, run line by line against a fake Slack. Only `git clone` is replaced by a link to
    # this checkout (no network here).
    readme = text(README)
    home = tmp_path / "home"
    home.mkdir()
    fake = FakeSlack()
    env = {"HOME": str(home), "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "SLACK_DM_API": fake.url}

    def sh(script, stdin=""):
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], input=stdin, capture_output=True, text=True,
                           env=env, cwd=tmp_path, timeout=60)
        assert r.returncode == 0, f"{script}\n{r.stderr}"
        return r.stdout

    try:
        install = bash_block_after(readme, "## Install")
        clone = next(l for l in install.splitlines() if l.startswith("git clone"))
        sh(install.replace(clone, f"mkdir -p ~/code && ln -s {shlex.quote(str(ROOT))} ~/code/orchplay"))
        store, user_id = bash_block_after(readme, "### 2. Store the token and your member ID"), None
        sh(store, stdin="xoxb-test-token\n")
        assert (home / ".config/slack-dm/token").read_text() == "xoxb-test-token\n"
        assert (home / ".config/slack-dm/token").stat().st_mode & 0o077 == 0
        member = readme.split("\n" + "Your member ID:", 1)[1].split("```bash\n", 1)[1].split("```", 1)[0]
        sh(member)
        user_id = re.search(r"SLACK_DM_USER=(\w+)", member).group(1)

        try_it = bash_block_after(readme, "### 3. Try it").splitlines()
        setup = next(l for l in try_it if l.startswith("S="))
        post = next(l for l in try_it if "$S post" in l)
        poll = next(l for l in try_it if l.startswith("$S poll"))
        printed = sh(f"{setup}\n{post}")
        expected = re.search(r'# prints "(.*)"', post).group(1)  # "#1 <ts>"
        assert re.fullmatch(re.escape(expected).replace(re.escape("<ts>"), r"\d+\.\d+") + "\n", printed), printed
        assert "1.1 Did it reach your phone?" in fake.posts[0]  # {N} became the message number

        sample = json.loads(poll.split("#", 1)[1])  # {"ts": "...", "text": "1.1.A"}
        fake.history = [{"ts": "1001.000100", "bot_id": "B1", "text": fake.posts[0]},
                        {"ts": "1002.000100", "user": user_id, "text": sample["text"]}]
        got = json.loads(sh(f"{setup}\n{poll}"))
        assert set(got) == set(sample) and got["text"] == sample["text"]
        assert sh(f"{setup}\n{poll}") == ""  # "poll prints nothing when there is no new reply"
    finally:
        fake.server.shutdown()


def test_readme_command_that_starts_the_orchestrator_works_as_written(tmp_path):
    readme = text(README)
    home, fake = tmp_path / "home", tmp_path / "fake"
    (home / ".claude/skills").mkdir(parents=True)
    (home / "code").mkdir()
    (home / ".claude/skills/orch").symlink_to(ROOT / "orch")
    (fake / "bin").mkdir(parents=True)
    (fake / "bin/herdr").write_text(FAKE_CMD)
    (fake / "bin/herdr").chmod(0o755)
    agent = [{"agent": {"agent_status": "idle", "state_change_seq": 1}},
             {"agent": {"agent_status": "working", "state_change_seq": 2}}]
    (fake / "responses.json").write_text(json.dumps({
        "workspace list": {"workspaces": []}, "pane list": {"panes": []},
        "workspace create": {"root_pane": {"pane_id": "w1:p1"}}, "agent get": agent}))
    step2 = readme.split("2. Give the orchestrator a home", 1)[1].split("```bash\n", 1)[1].split("```", 1)[0]
    step4 = readme.split("4. Start the orchestrator", 1)[1].split("```bash\n", 1)[1].split("```", 1)[0]
    script = (step2.replace("~/code/orchplay", shlex.quote(str(ROOT))) + step4).replace("\\\n", " ")
    env = {"HOME": str(home), "FAKE_DIR": str(fake), "PATH": f"{fake / 'bin'}:{Path(sys.executable).parent}:/usr/bin:/bin"}
    r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, env=env,
                       cwd=tmp_path, stdin=subprocess.DEVNULL, timeout=60)
    assert r.returncode == 0, r.stderr
    assert (home / "code/orchestrator/CLAUDE.md").read_text() == text(ROOT / "orchestrator/CLAUDE.template.md")
    assert (home / "code/orchestrator/.claude/settings.json").read_text() == text(ROOT / "orchestrator/settings.json")
    calls = [json.loads(l)["args"] for l in (fake / "calls.jsonl").read_text().splitlines()]
    start = next(c for c in calls if c[:2] == ["agent", "start"])
    assert start[2] == "orchestrator"  # the name orch-tick prompts by default (ORCH_AGENT)
    assert 'AGENT="${ORCH_AGENT:-orchestrator}"' in text(ROOT / "orchestrator/bin/orch-tick")
    prompt = next(c for c in calls if c[:2] == ["agent", "prompt"])
    assert prompt[3] == "Read CLAUDE.md, post an online message to #orchestrator, and start the watch."
    # --no-footer: no rules after it


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_docs_parse(doc):
    # Every documented call can be read by the checks above (balanced quotes): a broken one would be skipped silently.
    for var, name in (("O", "orch"), ("S", "slack-dm")):
        for rest in invocations(text(doc), var, name):
            parse(rest, {"--machine", "--channel", "--as"})


def test_readme_links_every_skill_orch_runs_and_each_one_has_front_matter():
    links = re.findall(r"ln -sT ~/code/orchplay/(\S+) ~/\.claude/skills/(\S+)", text(README))
    assert all(source == name for source, name in links), links
    linked = {name for _, name in links}
    assert linked == {p.parent.name for p in ROOT.glob("*/SKILL.md")}
    assert set(re.findall(r'skill_command\([^)]*, "([\w-]+)"\)', text(ORCH))) <= linked
    for name in linked:
        front = re.match(r"---\n(.*?)\n---\n", text(ROOT / name / "SKILL.md"), re.S)
        assert front, f"{name}: no front matter"
        fields = dict(line.split(": ", 1) for line in front.group(1).splitlines())
        assert fields["name"] == name and fields["description"]
        for key, value in fields.items():
            assert value[0] in "\"'" or (": " not in value and " #" not in value), \
                f"{name}: {key}: unquoted, ': ' breaks YAML and ' #' starts a comment that cuts the value off"


def test_orch_retire_finds_a_handoff_named_the_way_the_handoff_skill_says(env):
    project = env["home"] / "code/proj"
    command = next(l for l in code_lines(text(ROOT / "handoff/SKILL.md")) if l.startswith("date +"))
    name = subprocess.run(["bash", "-c", command], capture_output=True, text=True, check=True).stdout.strip()
    handoff = fresh_handover(project, name=name)
    agents = [lifecycle_agent(env, s, n, str(project)) for s, n in [("done", 3), ("working", 4), ("done", 5)]]
    r = run(env, {"agent get": agents}, "retire", "fixer")
    assert r.returncode == 0, r.stderr
    assert str(handoff) in r.stdout
    assert calls(env)[-1]["args"] == ["pane", "close", "w9:p1"]
