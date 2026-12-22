# orchplay

**One agent manages your coding agents, so you do not have to babysit them.** You talk only to the **orchestrator**,
a Claude Code agent in [Herdr](https://herdr.dev). Three times a workday it wakes up and goes through your projects:
it hands the next tasks to Claude Code, Codex and omp agents, follows up, gives stuck agents a push, and checks
finished work before you see it, sending back what falls short. Only the decisions that are yours reach you, on
**Slack**, numbered, so that you answer them from your phone in one line.

[![orchplay demo, 20 seconds: the orchestrator hands a task to an omp agent in Herdr, checks the finished work, and asks on Slack only when a decision is yours](docs/orchplay-demo.gif)](https://github.com/user-attachments/assets/9b56f83c-a0ac-4d7b-bfef-6ec2844f73f3)

*Click the animation for the full 88-second video.*

## Who it is for

You run more than one coding agent (Claude Code, Codex or omp), and you cannot watch them all day. You want them to
keep working while you are away. You want them to ask you only when a decision is really yours.

## What you need

- **[Herdr](https://herdr.dev).** Your agents run inside Herdr, a terminal app for coding agents. The orchestrator
  controls them through Herdr. Without Herdr, `orch` and the orchestrator do not work.
- **A Slack workspace** where you can add an app. The questions come to your phone there.
- Linux, bash and python3 3.8 or newer. There are no Python packages to install. The full list is in [Requirements](#requirements).

`slack-dm` also works alone, without Herdr. If you only want your agents to ask you on Slack, set up only slack-dm.

## Quick start

1. [Install](#install): clone this repository and link the two skills into `~/.claude/skills/`.
2. [Create the Slack app](#1-create-the-slack-app), then
   [store its token and your member ID](#2-store-the-token-and-your-member-id).
3. [Send yourself a test message](#3-try-it) and answer it on your phone.
4. Install Herdr, then [set up the orchestrator](#set-up-the-orchestrator): give it a home and a guide, start it, and
   add its routines to cron.

Steps 1 to 3 take about 5 minutes. Step 4 takes longer, because you write the orchestrator's guide for your own
projects.

## Why

Running several coding agents is a lot of small management: start the next task, notice the agent that is stuck,
check whether "done" is really done, find the one question that needs you. Done by hand, project by project, it
takes your day. And when you are away, the agents stop and wait, or they guess.

orchplay gives that management to an agent and keeps your part small:

- **You set the standard and make the decisions; the orchestrator does the rest.** It dispatches, follows up and
  checks the work, itself or with a reviewer agent, and sends back what does not meet your standard.
- **It asks over Slack, never only in the terminal.** Reports, questions and demo videos go to your phone.
- **Every message and question has a number.** You answer `20.1.A 21.1.B`, hours later, and each answer still finds
  its question. The midday sweep posts again what is still waiting for you.

## What is in this repository

| Directory | What it is | Needs |
|---|---|---|
| [`slack-dm/`](slack-dm/) | A skill and CLI: any agent posts to you on Slack (text or files) and reads your replies. Numbered messages, at-least-once delivery, one state per channel. Works on its own. | bash, python3, a Slack bot |
| [`orch/`](orch/) | A skill and CLI for the orchestrator: every Herdr agent's state, dispatch (workspace, tab, agent, task), follow-ups, collect results, retire with a handoff. | Herdr, python3 |
| [`orchestrator/`](orchestrator/) | A template of the orchestrator's operating guide (its `CLAUDE.md`), and `orch-tick`, which cron uses to send it daily routines. | cron, Herdr |

Each skill directory can be dropped into `~/.claude/skills/` as it is. Both scripts use only the Python standard
library.

## Numbered conversations

Every message the agent posts starts with `#N`, a number counted per channel. Questions inside it are `N.1`, `N.2`,
…; options are A, B, C, D. The agent writes `{N}.1` and slack-dm fills in the number, so the agent never guesses it.

```text
Bot  #20 [Claude Code · billing] The migration script is ready. Before I run it:
     20.1 Run it on staging first? A) yes  B) no, straight to production
     20.2 Keep the old column for a week? A) yes  B) drop it now
Bot  #21 [Claude Code · billing] Unrelated: the CI cache is broken.
     21.1 Fix it now or open an issue? A) fix now  B) issue
     (you are in a meeting; you answer an hour later)
You  20.1.A 20.2.A 21.1.B
Bot  #22 [Claude Code · billing] Got it: staging first and keep the column (20.1.A, 20.2.A);
     I opened an issue for the CI cache (21.1.B).
```

The prefix `[Claude Code · billing]` says which agent wrote it and in which project directory.

## Requirements

- Linux with bash and GNU coreutils (`date -d`, `timeout`).
- python3 3.8 or newer, on the machine that runs `slack_dm.py` and for `orch`.
- [Herdr](https://herdr.dev) for `orch` and `orch-tick`.
- ssh, only if `slack_dm.py` runs on another host.
- To run the tests: Docker (as CI does), or python3 with pytest (see [Tests](#tests)).

## Install

```bash
git clone https://github.com/stillcuriouscat/orchplay.git ~/code/orchplay
mkdir -p ~/.claude/skills
ln -s ~/code/orchplay/slack-dm ~/.claude/skills/slack-dm
ln -s ~/code/orchplay/orch ~/.claude/skills/orch
```

Claude Code finds the skills there. Other agents can run the scripts by path; the `SKILL.md` files are their manuals
too.

## Set up slack-dm

### 1. Create the Slack app

At <https://api.slack.com/apps> choose **Create New App -> From a manifest**, pick your workspace and paste:

```yaml
display_information:
  name: slack-dm
features:
  app_home:
    home_tab_enabled: false
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
  bot_user:
    display_name: slack-dm
    always_online: true
oauth_config:
  scopes:
    bot:
      - chat:write
      - im:write
      - im:history
      - channels:read
      - channels:history
      - groups:read
      - groups:history
      - files:write
settings:
  org_deploy_enabled: false
  socket_mode_enabled: false
  token_rotation_enabled: false
```

Then **Install to Workspace** and copy the **Bot User OAuth Token** (`xoxb-…`).

| Scope | Used for |
|---|---|
| `chat:write` | posting messages |
| `im:write` | opening the bot's DM with you |
| `im:history` | reading your replies in that DM |
| `channels:read`, `groups:read` | `slack-dm channels` and `--channel '#name'` |
| `channels:history`, `groups:history` | reading replies in public and private channels |
| `files:write` | `slack-dm upload` |

The **Messages tab** settings let you write to the bot in its DM. No Events API, no Socket Mode and no public URL:
slack-dm only polls.

### 2. Store the token and your member ID

```bash
mkdir -p ~/.config/slack-dm
(umask 077 && cat > ~/.config/slack-dm/token)   # paste the xoxb-… token, press Enter, then Ctrl-D
```

Your member ID: in Slack, open your profile, click **⋮ (More)** and **Copy member ID**. Then:

```bash
echo 'SLACK_DM_USER=U012AB3CD' >> ~/.config/slack-dm/config   # your ID instead of the example
```

If the token is in a password manager or another tool's config, give a command that prints it instead of the token
file, for example `SLACK_DM_TOKEN_CMD=pass show slack/bot`.

### 3. Try it

```bash
S=~/.claude/skills/slack-dm/slack-dm
printf 'Test message. {N}.1 Did it reach your phone? A) yes  B) no' | $S post   # prints "#1 <ts>"
# answer "1.1.A" in the bot's DM (in Slack, under Apps: slack-dm), then:
$S poll                                                                     # {"ts": "...", "text": "1.1.A"}
```

`poll` prints nothing when there is no new reply. An error names what is missing; see
[docs/troubleshooting.md](docs/troubleshooting.md).

For a channel, invite the bot first (`/invite @slack-dm`), then use `--channel '#name'`. Give each agent that runs
at the same time its own channel: one channel has one poller at a time.

### Running slack_dm.py on another host

By default everything runs on your machine. If the bot token should stay on a server, or agents on several machines
should share the message numbers, let `slack_dm.py` run there:

- On your machine: `SLACK_DM_HOST=<ssh destination>` (environment or `~/.config/slack-dm/config`). It must work with
  `ssh -o BatchMode=yes`, so use a key and `~/.ssh/config`.
- On the host: python3, plus the token and `~/.config/slack-dm/config` with `SLACK_DM_USER` as above.

Nothing is installed on the host: the wrapper sends `slack_dm.py` over ssh stdin on every call. State, log and the
upload copies stay on the host; a file to upload goes there over ssh first.

### slack-dm settings

Each setting is an environment variable or a `NAME=value` line in `~/.config/slack-dm/config` (another file:
`SLACK_DM_CONFIG`). The environment wins. Lines starting with `#` are comments; quotes around a value are optional.
The default paths follow `XDG_CONFIG_HOME` and `XDG_STATE_HOME` when those are set.

| Setting | Default | Read on | Meaning |
|---|---|---|---|
| `SLACK_DM_USER` | (required) | the host | Your Slack member ID. The bot DMs and mentions you; only your messages count as replies. |
| `SLACK_DM_TOKEN_FILE` | `~/.config/slack-dm/token` | the host | File with the bot token (`chmod 600`). |
| `SLACK_DM_TOKEN_CMD` | | the host | Shell command that prints the token; used instead of the file. 30 s limit. |
| `SLACK_DM_STATE_DIR` | `~/.local/state/slack-dm` | the host | Message numbers, read positions, poller leases, `dm.log`, upload copies. |
| `SLACK_DM_HOST` | (empty: this machine) | your machine | ssh destination that runs `slack_dm.py`; `local` also means this machine. |
| `SLACK_DM_CHANNEL` | `dm` | your machine | Default for `--channel`. |
| `SLACK_DM_AS` | `Claude Code` | your machine | Default for `--as`: the name in the prefix, and the poller identity. |
| `SLACK_DM_API` | `https://slack.com/api/` | the host | API base URL (the tests use a fake one). |

"The host" is the machine that runs `slack_dm.py`: your own machine unless `SLACK_DM_HOST` is set.

## Set up the orchestrator

1. Install Herdr and work inside it. Check that orch reaches it: `~/.claude/skills/orch/orch status` prints one
   line per agent Herdr runs, or nothing when there is none yet. `herdr not found on PATH` means Herdr is not
   installed; `herdr ... failed` means orch cannot reach it.
2. Give the orchestrator a home and its guide:
   ```bash
   mkdir -p ~/code/orchestrator
   cp ~/code/orchplay/orchestrator/CLAUDE.template.md ~/code/orchestrator/CLAUDE.md
   ```
   Fill in the `<placeholders>` and delete what you do not need.
3. In Slack, create `#orchestrator` and invite the bot.
4. Start the orchestrator in Herdr under the agent name `orchestrator`, for example:
   ```bash
   ~/.claude/skills/orch/orch dispatch --project ~/code/orchestrator --name orchestrator --no-footer \
     --prompt "Read CLAUDE.md, then post an online message to #orchestrator."
   ```
5. Install the routines: `crontab -e` and add the lines from
   [`orchestrator/crontab.example`](orchestrator/crontab.example), with `/path/to/checkout` replaced by the
   absolute path of your clone (for example `/home/you/code/orchplay`). Cron has a short `PATH`: `orch-tick` finds
   `herdr` in `~/.local/bin` or `/usr/local/bin`; anywhere else, set `PATH` in the crontab. `orch-tick` logs to
   `~/.local/state/orchestrator/tick.log`.
6. `orch retire` and `orch dispatch --load-handover` run two skills you provide; they are not in this repository:
   `handoff`, which must write `handoffs/HANDOVER_*.md` in the project, and `load-handover`, which reads the newest
   one. Without them, `retire` leaves the agent open and says that no new handoff file was found.

### orch settings

Environment variables or `NAME=value` lines in `~/.config/orch/config` (another file: `ORCH_CONFIG`); the
environment wins. An empty value counts as unset: `ORCH_TRUSTED_DIRS=` (or `ORCH_TRUSTED_DIRS=""`) still trusts
`~/code`. To trust no directory, name one that holds no projects, e.g. `ORCH_TRUSTED_DIRS=/nonexistent`.

| Setting | Default | Meaning |
|---|---|---|
| `ORCH_CLAUDE_MODEL`, `ORCH_CLAUDE_EFFORT` | (empty: Claude Code's own) | `--model` / `--effort` for dispatched Claude Code agents, unless the dispatch names others. |
| `ORCH_TRUSTED_DIRS` | `~/code` | Colon-separated directories whose projects `dispatch` may answer Claude's "trust this folder?" for. |
| `ORCH_FOOTER_FILE` | `orch/prompts/footer.txt` | Rules appended to every dispatched task. |
| `ORCH_SLACK_DM` | `slack-dm/slack-dm` next to `orch/` | The slack-dm script for `collect --slack`. |
| `ORCH_SLACK_CHANNEL` | `#orchestrator` | Where `collect --slack` posts. |
| `ORCH_STATE_DIR` | `~/.local/state/orchestrator` | `dispatch.jsonl`, the `orch-tick` log, and `locks/`, through which orch runs on this computer take turns (two dispatches to one new project, two collects resuming one agent). |

`orch-tick` reads only its environment, so set its variables in the crontab: `ORCH_AGENT` (the orchestrator's agent
name or pane id, default `orchestrator`) and `ORCH_STATE_DIR`.

## Using it

The agent-facing manuals are [`slack-dm/SKILL.md`](slack-dm/SKILL.md) and [`orch/SKILL.md`](orch/SKILL.md). In short:

```bash
S=~/.claude/skills/slack-dm/slack-dm
printf '%s' "text with {N}.1 questions" | $S [--channel C] [--as NAME] post   # prints "#N <ts>"
printf '%s' "note" | $S upload demo.mp4   # prints "#N <file id>"
$S poll                                   # new replies as JSON lines, then marked read
$S watch --until '21:30'                  # keep polling, print a notice while replies wait (run it in the
                                          # background, e.g. Claude Code's Monitor; read them with poll)
$S watch --until '21:30' --interval 30 --remind 600   # the defaults: poll every 30 s, repeat the notice every 600 s
$S watch --once --until '21:30'           # print the first replies like poll and exit (agents that see output
                                          # only at exit)
$S --channel C get <ts>                   # one message as JSON: who wrote it, text, permalink (read-only)
$S channels                               # the channels the bot is in, one JSON line each

O=~/.claude/skills/orch/orch
$O status                                 # every agent, blocked ones first; --json for a script
$O dispatch --project ~/code/app --name app-fix --prompt "Fix the failing login test"
$O dispatch --project ~/code/app --name app-docs --kind codex --prompt-file task.md
$O dispatch --project ~/code/app --name app-next --model opus --effort high --load-handover --prompt "Go on"
$O dispatch --project ~/code/app --name app-omp --kind omp --agent-arg=--omp-flag --prompt "..."  # omp's own flag
$O prompt app-fix "Also add a regression test"
$O collect app-fix --slack                # also: --timeout SEC (default 1500), --lines N (default 20)
$O ctx app-fix                            # context usage in percent
$O retire app-fix                         # also: --timeout SEC to wait for /handoff (default 900)
$O --machine build-box status             # the same on a saved Herdr machine (`herdr machine list`)
```

Options go before the command for slack-dm (`$S --channel C post`, not `$S post --channel C`); after the command
they are refused. `orch --help` and `orch <command> --help` list every option.

When a command fails, [docs/troubleshooting.md](docs/troubleshooting.md) explains its error message.

## How slack-dm works

- `slack-dm` (bash) parses options and runs `slack_dm.py` (Python), here or over ssh with the script on stdin.
- Each channel has a state file in the state directory (`state.json` for the DM, also when named by its ID; `state-<channel ID>.json` for a
  channel): the message counter, the timestamp read up to, and the current poller with its lease. `dm.log` records
  every message sent and received, one JSON line each: `kind` (`sent` or `received`), `channel`, `text`, and `ts`,
  the Slack message ts (posts and received messages only; an upload's line has none). With your workspace's URL,
  `https://<workspace>.slack.com/archives/<channel>/p<ts without the dot>` links to the message.
- **At-least-once delivery.** A poll is two steps: `peek` returns the new messages without moving the read position,
  the wrapper prints them, and only then `ack` moves it. If the connection drops in between, the next poll returns
  the same messages again; if the output cannot be written, nothing is marked read.
- **Only a command that ends marks messages read.** `poll` and `watch --once` hand their whole output over when they
  end. A `watch` that keeps running only prints `SLACK UNREAD <n> …` with the poll command to run, and repeats it
  until the messages are read: its output can sit in a pipe (a `grep` that holds the last line) and die with a
  killed watcher. When that watch printed the messages and marked them read itself, 7 replies were lost in a day.
- **Only your messages.** Messages from bots and other people are skipped (and marked read). The bot's own messages
  are skipped by author, so posting never moves the read position and never hides a reply.
- **Numbers never collide.** A file lock covers each post and poll on a channel; the counter goes up only after
  Slack accepted the message.
- **One poller per channel.** A poll records who polled; another `--as` identity is refused for 120 seconds after
  that, because two pollers would take each other's messages.
- **Uploads** use Slack's external upload flow (`files.getUploadURLExternal`, then `files.completeUploadExternal`),
  with the text as the file's message. `slack_dm.py` only takes files from its own upload directory and deletes that
  copy afterwards, also when the upload fails; your original file stays. Each copy has a random part in its name, so
  agents uploading files of the same name at once do not collide.

## Tests

```bash
make test                                           # in Docker, as CI does
```

Without Docker (Linux, bash, GNU coreutils, python3):

```bash
python3 -m pip install pytest==8.3.3
python3 -m pytest -q -p no:cacheprovider tests      # about three minutes
```

All tests are black-box tests through the command-line entry points, with a fake Slack API (a local HTTP server),
fake `ssh`/`scp`, and fake `herdr`, `notify-send` and `slack-dm` commands. They run in a Docker sandbox: non-root,
`--network none`, `--cap-drop=ALL`, `no-new-privileges`, read-only, with `/tmp` as tmpfs. CI runs the same command.
One test replays the lost-replies case with the `grep` of Claude Code's shell; it runs only when
`SLACK_DM_TEST_CLAUDE_BIN` names a claude binary mounted into the container. Tests marked `xfail` are known bugs,
each with its reason. [docs/testing.md](docs/testing.md) describes the fakes and how to write a new test.

After changing `dispatch`, `prompt`, `collect` or `retire`, also try them once in real Herdr: dispatch an agent that
answers with one line in a scratch project (not a real one: `/handoff` writes the project's files), `collect` its
answer, send a follow-up and `collect` again, then `retire` it and check that the handoff file exists and the pane is
gone.

## Limitations

- Linux only so far: the scripts use GNU `date -d` and `timeout`.
- slack-dm polls (every 30 s by default), so replies arrive with that delay.
- Only top-level messages are read, and replies in threads that are also sent to the channel. Such a reply comes
  with `reply_to`: the parent's ts, its `#N` and its first words, so the agent knows what it answers.
- A poll reads at most 50 messages after the read position (the bot's own count too), the oldest first; when more
  arrive between two polls, the rest come with the next poll.
- One human per configuration (`SLACK_DM_USER`), one poller per channel.
- Slack rate limits apply. An internal app (installed only in your own workspace) can poll every 30 s. An app that
  is distributed to other workspaces without a Slack Marketplace listing may call `conversations.history` only
  once a minute, for at most 15 messages.
- `orch` reads the agents' screens through Herdr (the `❯` prompt row, "API Error: Connection lost", background-agent
  rows, the context-usage line). A UI change in Claude Code or omp can break `collect` and `ctx`.
- `orch retire` and `--load-handover` need your own `handoff` and `load-handover` skills; Codex cannot run them.
- On a `--machine`, `~` in `ORCH_TRUSTED_DIRS` matches `/home/<user>` only.

## License

[MIT](LICENSE)
