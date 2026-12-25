# Testing orchplay

Every test is a black-box test: it runs a real entry point (`slack-dm/slack-dm`, `slack-dm/slack_dm.py` fed on
stdin the way the wrapper feeds it, `orch/orch`, `orchestrator/bin/orch-tick`, `orchestrator/bin/orch-refresh`,
`orchestrator/bin/orch-watch`) and replaces only what is outside this repository with fakes. No test imports the
scripts or calls their functions.

## Running the tests

With Docker (the same command CI runs):

```bash
make test
```

This builds `tests/Dockerfile` (Python 3.12 and pytest) and runs the suite as a non-root user with
`--network none`, `--cap-drop=ALL`, `no-new-privileges`, a read-only root file system and `/tmp` as tmpfs. The
checkout is mounted read-only, so a test that writes into the repository fails here.

Without Docker, on Linux with bash, GNU coreutils and python3:

```bash
python3 -m pip install pytest==8.3.3
python3 -m pytest -q -p no:cacheprovider tests
```

One test file or one test:

```bash
python3 -m pytest -q tests/test_orch.py
python3 -m pytest -q tests/test_slack_dm.py -k watch
```

A full run takes about seven minutes. The slowest parts are
`test_a_token_command_that_hangs_fails_after_30_seconds`, which waits out the real 30-second limit, the `watch`
tests, which run real background watchers for a few seconds each, and the orch tests, which poll the fake herdr
the way orch polls the real one. `test_prompt_exits_3_when_the_agent_has_not_taken_the_task_after_60_seconds`
checks orch's 60-second limit with a faster test clock, so it does not wait a real minute.

Expected result: everything passes, with one skipped test.

- `skipped`: the Claude Code `grep` replay of the lost-replies case runs only when `SLACK_DM_TEST_CLAUDE_BIN`
  names a claude binary; with `make test`, that binary must also be mounted into the container.
- `xfail`: known bugs, each with its reason in the `xfail` marker. Each one is `strict`: when the bug gets
  fixed, the test passes, and the run reports that as a failure. Then remove the marker. Three are open at the moment.

A clean run reads `348 passed, 1 skipped, 3 xfailed`.

`test_a_post_slack_took_but_answered_too_late_keeps_its_number` waits out slack_dm.py's real 30-second limit on
a Slack answer.

`test_two_agents_uploading_files_of_the_same_name_at_once_both_succeed` races two real uploads, so without the
fix it guards (a random part in the upload copy's name) it fails most runs, not every run.

## What the fakes are

| Test file | Entry point | Fakes |
|---|---|---|
| `tests/test_slack_dm.py` | `slack_dm.py` on stdin; the `slack-dm` wrapper | A local HTTP server that acts as the Slack Web API (`SLACK_DM_API` points at it); `ssh` that runs the remote command in a local `bash -c` (or `sh -c`, for a host whose login shell is not bash); `scp` that copies locally, or through a shell like scp's original protocol (the wrapper no longer calls it) |
| `tests/test_slack_dm_open.py` | `slack-dm open` and `close`, on the log that real `post` and `peek` runs write | The fake Slack of `test_slack_dm.py` |
| `tests/test_orch.py` | `orch/orch` | A recorder installed as `herdr`, `ssh` and `slack-dm` on `PATH`; it logs each call to `calls.jsonl` and answers from `responses.json`. For two orch runs at once, a herdr that keeps state instead (`STATEFUL_HERDR`) |
| `tests/test_orch_collect_scroll.py` | `orch/orch collect` | A herdr that keeps the view's state: scrolled up until ctrl+End arrives, or stuck |
| `tests/test_orch_tick.py` | `orchestrator/bin/orch-tick` under `bash` | `herdr` and `notify-send` recorders in `~/.local/bin`, with `PATH=/usr/bin:/bin` as under cron |
| `tests/test_orch_refresh.py` | `orchestrator/bin/orch-refresh`, with the real `orch/orch` | An orchestrator as `herdr` in `~/.local/bin` that writes the files each step should write and empties its screen on `/clear`; a `notify-send` recorder; a faster clock for `orch-refresh` |
| `tests/test_orch_watch.py` | `orchestrator/bin/orch-watch`, run the way cron runs it | A herdr that keeps the agents and their screens; the fake Slack for the unread messages |
| `tests/test_docs.py` | the docs themselves, against `orch --help`, `slack-dm --help` and runs of the README's own code blocks | The fake Slack and the fake herdr from the two files above |

Every test gets its own `HOME` under pytest's `tmp_path`, so config files, state, logs and handoff files never
touch your real ones. The orch tests also strip any `ORCH_*` and `XDG_*` variables from the environment they
inherit.

### The fake herdr (`tests/test_orch.py`)

`responses.json` maps a herdr verb (the first two arguments after an optional `--machine LABEL`, e.g.
`"agent get"`) to its answer:

- a dict or list value is printed as `{"result": ...}`, like herdr's JSON output;
- a string is printed as it is (screen text for `agent read` / `pane read`); with `--lines N`, only the last N
  lines;
- `{"rc": 1, "stdout": "..."}` prints that and exits with that code;
- a list gives successive calls successive answers, and the last answer repeats. Most dispatch tests script
  `agent get` this way, because orch polls it until `state_change_seq` changes.

A verb with no entry answers `{"result": {}}`. The keys `ssh` and `slack-dm` work the same way for those commands.

The recorder keeps no state, so two orch processes cannot see each other through it. The `herd` fixture installs
`STATEFUL_HERDR` as `herdr` instead: it keeps workspaces, panes and agents in `herd.json` (what one run creates, the
other sees), can take its time over a verb (`"delay": {"workspace create": 1}`, so that two runs overlap there), moves
an agent's `state_change_seq` on at `agent prompt` and then shows its `after_prompt` screen. It logs to `calls.jsonl`
like the recorder. `run_at_once` starts several orch processes together.

### The fake Slack (`tests/test_slack_dm.py`)

`FakeSlack` records what the scripts send (`posts`, `post_params`, `uploads`, `completed`, `opened`, `auth`) and
serves what a test sets: `history` (the messages `conversations.history` returns), `channels`, `fail_next` (the
next `chat.postMessage` fails with `channel_not_found`), `history_error`, `http_status` (the HTTP status of
every answer, 200 by default; 429 answers like Slack's rate limit) and `post_delay` (seconds `chat.postMessage`
waits before it answers, after it has taken the post: Slack posted it, but the answer comes late). By default `history` returns every
message, whatever `oldest` and `limit` say. Set `history_paged = True` to get what the Slack docs describe: pages of
the newest `limit` messages after `oldest`, newest first, with `has_more` and `response_metadata.next_cursor`.
`users.conversations` returns every channel in `channels` at once; set
`channels_page_size = N` to get N per page with a `next_cursor`, and read the cursors the script sent in
`channel_cursors`.

### The docs tests (`tests/test_docs.py`)

They keep the docs true. Every `orch` and `slack-dm` command and flag named in the docs must exist in the CLI's
`--help`, and every flag in `--help` must be in the README or the tool's `SKILL.md`. Relative links must point to a
file and heading that exist. `crontab.example` must match the routines table in `CLAUDE.template.md`. The README's
Install, "Store the token" and "Try it" blocks, and the command that starts the orchestrator, run as written
(only `git clone` is replaced by a link to the checkout) and must print what the README's comments say. The skills
the README links must be in the repository with a readable front matter, and `orch retire` must find a file named
the way `handoff/SKILL.md` says.

When one fails after you change a CLI, change the docs in the same commit. A flag the docs name that belongs to
another program (docker, ssh, herdr) goes into `OTHER_PROGRAMS_FLAGS`.

## Writing a new test

1. Drive the CLI the way a user or an agent does: through `run(...)`, `call(...)` or `tick(...)`, never by
   importing the script.
2. Assert on what the user sees: exit code, stdout and stderr, what reached the fake (Slack messages, herdr calls,
   notifications) and files the tool is documented to write (`dm.log`, `dispatch.jsonl`, `tick.log`).
3. Check that the test fails without the behaviour it guards: break that line of the script on purpose (delete
   the check, swap a flag), run the test and see it fail, then restore the line. A test that still passes when the
   behaviour is removed guards nothing.
4. Found a bug? Do not fix it in the same change. Add a test for the correct behaviour, mark it
   `@pytest.mark.xfail(strict=True, reason="bug: ...")`, and report it.

Use placeholders in test data: member IDs like `UHUMAN1`, hosts like `testhost` or `build-box`, `example.slack.com`
for links. No real names, IDs, tokens, host names or addresses.

## Manual check in real Herdr

The fakes answer the way Herdr answered when the tests were written, so a change to `dispatch`, `prompt`,
`collect` or `retire` also needs one run in real Herdr. In a scratch project (`/handoff` writes files there):

1. Dispatch an agent that answers with one line, and `collect` its answer.
2. Send a follow-up and `collect` again.
3. `retire` the agent. Check that the handoff file exists and the pane is gone.
