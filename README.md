# orchplay

**One agent manages your coding agents, so you do not have to babysit them.** You talk only to the **orchestrator**,
a Claude Code agent in [Herdr TUI](https://herdr.dev/tui/) (the terminal program, not the Herdr desktop app). It runs
your other agents, and only the decisions that are yours reach you, on Slack.

## What it does

- **You talk to one agent.** It gives the work to Claude Code, Codex and omp agents and follows up. Before an agent
  closes, it writes down where the work stands, so the next one can go on. ([Using it](#using-it))
- **You answer from your phone.** Reports, questions and demo videos come to Slack, in plain words. Each option says
  what happens if you pick it. ([Set up slack-dm](#set-up-slack-dm))
- **Every message and every question has a number.** You answer `20.1.A 21.1.B` in one line, hours later, and each
  answer finds its question. ([Example](#numbered-conversations))
- **No question gets lost.** What you have not answered is on one list, and comes again every workday at 14:00.
  ([What is still waiting](#what-is-still-waiting))
- **It checks on your projects three times a workday.** A morning report, a look at midday, a summary in the evening.
  ([Set up the orchestrator](#set-up-the-orchestrator))
- **A stopped agent does not sit there for hours.** When one is done, stuck or has a question, the orchestrator hears of
  it within two minutes. It checks the result, gets the agent going again, or passes the question on to you.
  ([orch-watch](#orch-watch))
- **The orchestrator gets up again by itself.** A small script looks at it every minute. If it hangs or quits,
  the script gets it going again, and sends the routines it missed. ([orch-watch](#orch-watch))
- **Work is checked before you see it.** A second agent compares it with what you asked for, in your own words, and
  sends back what falls short. ([Dispatch](orchestrator/CLAUDE.template.md#dispatch))
- **Small jobs get a small model.** When your quota runs low, fewer agents run. Two agents never work in the same copy
  of the code at once. ([Dispatch](orchestrator/CLAUDE.template.md#dispatch))
- **It keeps its promises.** When it says "at noon", it writes that down in `todo.md` and reads it in every routine.
  ([Promises](orchestrator/CLAUDE.template.md#promises-and-queued-work))
- **You say what it may decide alone.** At first that is the next step of work you gave it, sending work back and
  restarting a stuck agent. It asks before it spends money, deletes or publishes. The list grows when you say yes.
  ([What you decide](orchestrator/CLAUDE.template.md#what-you-decide))
- **Every night it starts fresh.** A long conversation makes an agent slow and forgetful. So it writes down where the
  work stands and starts a new one. In the morning it suggests chores that a script or an agent could take over.
  ([The nightly refresh](#the-nightly-refresh))

![orchplay demo, 20 seconds: the orchestrator hands a task to an omp agent in Herdr, checks the finished work, and asks on Slack only when a decision is yours](docs/orchplay-demo.gif)

[Watch the full 88-second animation](https://stillcuriouscat.com/orchplay/#video), with sound.

## Who it is for

You run more than one coding agent (Claude Code, Codex or omp), and you cannot watch them all day. You want them to
keep working while you are away. You want them to ask you only when a decision is really yours.

## What you need

- **[Claude Code](https://code.claude.com/docs/en/overview)**, installed and logged in: the orchestrator is one.
- **A computer that stays on.** While it sleeps, no routine and no nightly refresh runs.
- **[Herdr TUI](https://herdr.dev/tui/)**, a terminal app for coding agents. Your agents run inside it. The
  orchestrator controls them with its `herdr` command.
- **A Slack workspace** where you can add an app. The questions come to your phone there.
- Linux with bash, GNU coreutils and python3 3.8 or newer. There are no Python packages to install.

If you only want your agents to ask you on Slack, set up only `slack-dm`. It works without Herdr.

## Quick start

1. [Install](#install): clone this repository and link the skills into `~/.claude/skills/`.
2. [Create the Slack app](#1-create-the-slack-app), then
   [store its token and your member ID](#2-store-the-token-and-your-member-id).
3. [Send yourself a test message](#3-try-it) and answer it on your phone.
4. Install Herdr, then [set up the orchestrator](#set-up-the-orchestrator): give it a home and a guide, start it, and
   add its routines to cron.

## Why

Running several coding agents is a lot of small management: start the next task, notice the agent that is stuck,
check whether "done" is really done, find the one question that needs you. Done by hand, project by project, it
takes your day. And when you are away, the agents stop and wait, or they guess.

orchplay gives that management to an agent. You set the standard and make the decisions; the orchestrator does the
rest.

## What is in this repository

| Directory | What it is | Needs |
|---|---|---|
| [`slack-dm/`](slack-dm/) | A skill and CLI: any agent posts to you on Slack (text or files) and reads your replies. Numbered messages, at-least-once delivery, one state per channel. | bash, python3, a Slack bot |
| [`orch/`](orch/) | A skill and CLI for the orchestrator: every Herdr agent's state, dispatch (workspace, tab, agent, task), follow-ups, collect results, retire with a handoff. | Herdr, python3 |
| [`handoff/`](handoff/) | A skill: the agent writes down where the work stands, in `handoffs/` in the project. `orch retire` runs it. | git |
| [`load-handover/`](load-handover/) | A skill: a new agent reads the newest handoff and checks it against git. `orch dispatch --load-handover` runs it. | git |
| [`orchestrator/`](orchestrator/) | A template of the orchestrator's operating guide (its `CLAUDE.md`), and three scripts for cron: `orch-tick` sends it the daily routines, `orch-watch` tells it when an agent stops and keeps it going, `orch-refresh` gives it a fresh context every night. | cron, Herdr |

## Numbered conversations

Every message the agent posts starts with `#N`, a number counted per channel. Questions inside it are `N.1`, `N.2`,
…; options are A, B, C, D. The agent writes `{N}.1` and slack-dm fills in the number.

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

### What is still waiting

`slack-dm open` lists the questions you have not answered and the messages you sent that got no reply. It works them
out from its own log and does not ask Slack, so it knows what `poll` or `watch` has fetched. After the example
above, say you answer only `20.1.A` and ask for one more thing:

```text
$ slack-dm open
Open questions:
20.2  12-24  Keep the old column for a week? A) yes  B) drop it now
21.1  12-24  Fix it now or open an issue? A) fix now  B) issue
Messages from the user with no reply yet:
12-24 15:02  20.1.A, and check the disk too
```

- An answer is `20.1.A`, `20.1A` or `20.1 A`, in either case, several in one message if you like. `20A` or `20 A`
  answers every question of #20 with A. A letter after a space counts only when punctuation, another number or the
  end of the line follows it: `20 a few things` answers nothing.
- In a reply to the thread (also sent to the channel), `A` answers a message that has one question, and `1A 2B`
  answer its questions 1 and 2.
- What the program cannot be sure of stays open. When you answer in your own words, or a question no longer matters,
  the agent takes it off the list: `slack-dm close 21.1`.
- A question is found where `N.1` starts a line, so write each on its own line.

## Install

```bash
git clone https://github.com/stillcuriouscat/orchplay.git ~/code/orchplay
mkdir -p ~/.claude/skills
ln -sT ~/code/orchplay/slack-dm ~/.claude/skills/slack-dm
ln -sT ~/code/orchplay/orch ~/.claude/skills/orch
ln -sT ~/code/orchplay/handoff ~/.claude/skills/handoff
ln -sT ~/code/orchplay/load-handover ~/.claude/skills/load-handover
```

Claude Code finds the skills there. Other agents can run the scripts by path; the `SKILL.md` files are their manuals
too.

Or copy only the four skills with the [`skills`](https://skills.sh) CLI (needs Node.js 22.20 or newer):

```bash
npx skills add stillcuriouscat/orchplay -g -a claude-code -s '*'
```

This way does not bring `orchestrator/`. To [set up the orchestrator](#set-up-the-orchestrator), clone the repository.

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

The **Messages tab** settings let you write to the bot in its DM.

### 2. Store the token and your member ID

```bash
mkdir -p ~/.config/slack-dm
(umask 077 && cat > ~/.config/slack-dm/token)   # paste the xoxb-… token, press Enter, then Ctrl-D
```

Your member ID: in Slack, open your profile, click **⋮ (More)** and **Copy member ID**. Then:

```bash
echo 'SLACK_DM_USER=U012AB3CD' >> ~/.config/slack-dm/config   # your ID instead of the example
```

### 3. Try it

```bash
S=~/.claude/skills/slack-dm/slack-dm
printf 'Test message. {N}.1 Did it reach your phone? A) yes  B) no' | $S post   # prints "#1 <ts>"
# answer "1.1.A" in the bot's DM (in Slack, under Apps: slack-dm), then:
$S poll                                                                     # {"ts": "...", "text": "1.1.A", "asked": ["#1 ..."]}
```

`poll` prints nothing when there is no new reply. [docs/troubleshooting.md](docs/troubleshooting.md) explains the
error messages.

For a channel, invite the bot first (`/invite @slack-dm`), then use `--channel '#name'`. Give each agent that runs
at the same time its own channel: one channel has one poller at a time.

### Running slack_dm.py on another host

By default everything runs on your machine. If the bot token should stay on a server, or agents on several machines
should share the message numbers, let `slack_dm.py` run there:

- On your machine: `SLACK_DM_HOST=<ssh destination>` (environment or `~/.config/slack-dm/config`). It must work with
  `ssh -o BatchMode=yes`, so use a key and `~/.ssh/config`.
- On the host: python3, plus the token and `~/.config/slack-dm/config` with `SLACK_DM_USER` as above.

You install orchplay only on your machine: the wrapper sends `slack_dm.py` to the host over ssh on every call. The
state and the log are on the host.

### slack-dm settings

Each setting is an environment variable or a `NAME=value` line in `~/.config/slack-dm/config` (another file:
`SLACK_DM_CONFIG`). The environment wins. Lines starting with `#` are comments; quotes around a value are optional.
The default paths follow `XDG_CONFIG_HOME` and `XDG_STATE_HOME` when those are set.

| Setting | Default | Read on | Meaning |
|---|---|---|---|
| `SLACK_DM_USER` | (required) | the host | Your Slack member ID. The bot DMs and mentions you; only your messages count as replies. |
| `SLACK_DM_TOKEN_FILE` | `~/.config/slack-dm/token` | the host | File with the bot token (`chmod 600`). |
| `SLACK_DM_TOKEN_CMD` | | the host | Shell command that prints the token, for example `pass show slack/bot`; used instead of the file. 30 s limit. |
| `SLACK_DM_STATE_DIR` | `~/.local/state/slack-dm` | the host | Message numbers, read positions, poller leases, `dm.log`, upload copies. |
| `SLACK_DM_HOST` | (empty: this machine) | your machine | ssh destination that runs `slack_dm.py`; `local` also means this machine. |
| `SLACK_DM_CHANNEL` | `dm` | your machine | Default for `--channel`. |
| `SLACK_DM_AS` | `Claude Code` | your machine | Default for `--as`: the name in the prefix, and the poller identity. |
| `SLACK_DM_API` | `https://slack.com/api/` | the host | API base URL (the tests use a fake one). |

"The host" is the machine that runs `slack_dm.py`: your own machine unless `SLACK_DM_HOST` is set.

## Set up the orchestrator

1. Install [Herdr TUI](https://herdr.dev/tui/), run `herdr`, and do the next steps inside it. Check that orch reaches
   it: `~/.claude/skills/orch/orch status` prints one line per agent Herdr runs, or nothing when there is none yet.
2. Give the orchestrator a home and its guide:
   ```bash
   mkdir -p ~/code/orchestrator/.claude
   cp ~/code/orchplay/orchestrator/CLAUDE.template.md ~/code/orchestrator/CLAUDE.md
   cp ~/code/orchplay/orchestrator/settings.json ~/code/orchestrator/.claude/settings.json
   ```
   The guide works as it is. Write your own standards into it when you like. `settings.json` keeps the orchestrator
   from stopping at a permission question while you are away ([what it may do](#what-the-orchestrator-may-do)).
3. In Slack, create `#orchestrator` and invite the bot.
4. Start the orchestrator in Herdr under the agent name `orchestrator`, for example:
   ```bash
   ~/.claude/skills/orch/orch dispatch --project ~/code/orchestrator --name orchestrator --no-footer \
     --prompt "Read CLAUDE.md, post an online message to #orchestrator, and start the watch."
   ```
   Then give it work in `#orchestrator`, for example: "In ~/code/app, fix the failing login test."
5. Install the routines:
   ```bash
   (crontab -l 2>/dev/null; sed "s|/path/to/checkout|$HOME/code/orchplay|" \
     ~/code/orchplay/orchestrator/crontab.example) | crontab -
   ```
   This adds five lines: the routines at 09:50, 14:00 and 21:30, Monday to Friday; the
   [nightly refresh](#the-nightly-refresh) at 02:00; and [`orch-watch`](#orch-watch), every minute. To stop one, delete
   its line with `crontab -e`. `orch-tick` and `orch-refresh` log to `~/.local/state/orchestrator/tick.log`.
6. Before `orch retire` closes an agent, the agent writes a handoff file, `handoffs/HANDOVER_<time>.md`, in its
   project. To keep these files out of git, add `handoffs/` to the project's `.gitignore`.

### What the orchestrator may do

Its `.claude/settings.json` lets it run `slack-dm` and `orch`, read the screens of its agents and your projects under
`~/code`, and write its own files: `todo.md`, `reflect/`, `handoffs/` and its guide, `CLAUDE.md`. When something else
would stop at a permission question, the settings refuse it and the orchestrator goes on: with nobody there to say yes,
one question would hold up everything. To let it do more, add a rule to `permissions.allow`. In auto mode Claude Code
itself decides about everything else, so there the orchestrator can also change and commit files in your projects.

The agents it starts have the permissions of your own Claude Code. Claude Code 2.1.283 and newer start in auto mode, and
the agents work without asking. If yours starts in Manual mode, an agent stops at its first edit, and only you can say
yes, at the computer. Then set `"permissions": {"defaultMode": "auto"}` in `~/.claude/settings.json`.

### orch-watch

cron runs `orch-watch` every minute, so that nothing waits for the next routine. What you see once it is installed:

- When a dispatched agent ends a turn, stops at a box, starts its reply with `[NEEDS ORCHESTRATOR]`, or is gone
  while at work, the orchestrator gets a `[Watch]` message within two minutes. A turn that leaves the agent's own background work
  running is told when that work ends (a command that never ends, such as a server: after 30 minutes).
- When the orchestrator stands at a box for 5 minutes, it gets Esc, and asks you on Slack instead.
- When its Claude Code exits or its pane is closed, it is started again there with `claude --continue`.
- A routine that did not get through is sent late.
- When your Slack messages stay unread for two minutes, the idle orchestrator is told to read them.
- After an `API Error` it is told to go on, at most three times.

Nothing is typed behind text that you have not sent: `orch-watch`, `orch-tick` and `orch-refresh` leave the
orchestrator's input box alone while your text is in it. Text that stays there unchanged for 30 minutes while something
waits to be told is put aside with Claude Code's stash (`ctrl+s`), and it is back in the box right after. Your routine
gets through, and you lose nothing. The nightly refresh does not do this: it stops and says why.

To stop `orch-watch`, run `crontab -e` and delete the
`orch-watch` line; do that before you quit the orchestrator on purpose, or it comes back. It logs what it did to
`~/.local/state/orchestrator/watch.log`.

It takes `ORCH_AGENT` and `ORCH_WATCH_WAIT` (seconds a box or an API error may stand, default 300) from its
environment, so set them in the crontab. The other settings are orch's.

### The nightly refresh

An orchestrator reads dozens of messages a day. Its context only grows: it gets slower, costs more tokens and mixes
things up. And it does the same chores by hand day after day, because nobody stops to ask whether a script could do
them. So every night at 02:00 `orch-refresh`:

1. waits until the orchestrator is free;
2. asks it to look back at its day, while the day is still in its context, and to write at most three things it could
   hand off or automate to `reflect/<date>.md` in its directory;
3. runs `/handoff`, and checks that a new handoff file was written;
4. runs `/clear` and then `/load-handover`, so it starts the next day with a small context that knows where the work
   stands, and tells it to go back to work.

In the morning report on Slack you get the suggestions as questions:

```text
Bot  #31 [Orchestrator] Good morning. From yesterday:
     31.1 I wrote the same release notes by hand 3 times. Make it a script? A) do it  B) no
     31.2 You asked twice for the CI state of every project. Post it at 14:00? A) do it  B) no
You  31.1.A 31.2.B
```

On A the orchestrator gives the work to an agent. On B it notes it in `reflect/declined.md` and does not suggest it
again.

Nothing is cleared unless the handoff was written. A permission question that one of these steps runs into waits 5
minutes, then `orch-refresh` refuses it (Esc). `orch-watch` says nothing during these steps, so no news is cleared
away with the rest. When the orchestrator is still busy at 08:00, or a step fails, `orch-refresh` stops, says why in
`tick.log` and shows a desktop notification; the next morning report says it too.

If you set up the orchestrator before `orch-watch` and `orch-refresh` were added: do step 2 again and put your own
changes back into both files, then add their two lines of `orchestrator/crontab.example` with `crontab -e`.

### orch settings

Environment variables or `NAME=value` lines in `~/.config/orch/config` (another file: `ORCH_CONFIG`); the
environment wins. An empty value means the default.

| Setting | Default | Meaning |
|---|---|---|
| `ORCH_CLAUDE_MODEL`, `ORCH_CLAUDE_EFFORT` | (empty: Claude Code's own) | `--model` / `--effort` for dispatched Claude Code agents, unless the dispatch names others. |
| `ORCH_TRUSTED_DIRS` | `~/code` | Colon-separated directories whose projects `dispatch` may answer Claude's "trust this folder?" for. To trust none, use `/nonexistent`. |
| `ORCH_FOOTER_FILE` | `orch/prompts/footer.txt` | Rules appended to every dispatched task. |
| `ORCH_SLACK_DM` | `slack-dm/slack-dm` next to `orch/` | The slack-dm script for `collect --slack`. |
| `ORCH_SLACK_CHANNEL` | `#orchestrator` | Where `collect --slack` posts. |
| `ORCH_STATE_DIR` | `~/.local/state/orchestrator` | `dispatch.jsonl`, the `orch-tick` log and orch's lock files. |

`orch-tick` and `orch-refresh` read only their environment, so set their variables in the crontab: `ORCH_AGENT` (the
orchestrator's agent name or pane id, default `orchestrator`) and `ORCH_STATE_DIR`. `orch-refresh` also reads
`ORCH_REFRESH_UNTIL`: the time of day, `HH:MM`, at which it gives up on a busy orchestrator (default `08:00`).

## Using it

The agent-facing manuals are [`slack-dm/SKILL.md`](slack-dm/SKILL.md) and [`orch/SKILL.md`](orch/SKILL.md). In short:

```bash
S=~/.claude/skills/slack-dm/slack-dm
printf '%s' "text with {N}.1 questions" | $S [--channel C] [--as NAME] post   # prints "#N <ts>"
printf '%s' "note" | $S upload demo.mp4   # prints "#N <file id>"
$S poll                                   # new replies as JSON lines, then marked read
$S open                                   # questions with no answer, your messages with no reply
$S close 20.1 21                          # take 20.1 and every question of #21 off that list
$S watch --until '21:30'                  # keep polling, print a notice while replies wait (run it in the
                                          # background, e.g. Claude Code's Monitor; read them with poll)
$S watch --until '21:30' --interval 30 --remind 600   # the defaults: poll every 30 s, repeat the notice every 600 s
$S watch --once --until '21:30'           # print the first replies like poll and exit (agents that see output
                                          # only at exit)
$S --channel C get <ts>                   # one message as JSON: who wrote it, text, permalink (read-only)
$S channels                               # the channels the bot is in, one JSON line each
$S unread [--min-age 120]                 # for a script: one line when messages wait; marks nothing read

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
$O git ~/code/app log --oneline -5       # look at a repository: log, status, diff or show, nothing that writes
$O --machine build-box status             # the same on a saved Herdr machine (`herdr machine list`)
```

`post` does not send a message that offers `A)` `B)` without a question number, because you could not answer it by
number. When a message asks nothing, `$S --no-question post` sends it as it is (`upload` too).

For slack-dm, options go before the command: `$S --channel C post`. `orch --help` and
`orch <command> --help` list every option. When a command fails, [docs/troubleshooting.md](docs/troubleshooting.md)
explains its error message.

## How slack-dm works

- `slack-dm` (bash) parses options and runs `slack_dm.py` (Python), here or over ssh with the script on stdin.
- Each channel has a state file in the state directory (`state.json` for the DM, `state-<channel ID>.json` for a
  channel): the message counter, the timestamp read up to, the current poller, and the questions closed by hand.
  `dm.log` records every message sent and received, one JSON line each: `kind` (`sent` or `received`), `channel`,
  `text`, and `ts`, the Slack message ts (an upload's line has none). With your workspace's URL,
  `https://<workspace>.slack.com/archives/<channel>/p<ts without the dot>` links to the message. For `open`, a thread
  reply's line also has `reply_to`, a sent line has `read` (how far your messages had been read), and an upload's
  line has `at` (the time).
- **At-least-once delivery.** slack-dm prints the new messages first and marks them read after that. If the
  connection drops in between, the next poll returns the same messages again. A poll returns at most 50 messages,
  the oldest first; the next poll returns the rest.
- **`poll` and `watch --once` mark messages read.** A `watch` that keeps running prints `SLACK UNREAD <n> …` with
  the poll command to run, and repeats it until the messages are read.
- **Only your messages count.** slack-dm skips messages from bots and other people.
- **Every message has its own number.** A file lock covers each post and poll on a channel, so two agents never get
  the same number.
- **One poller per channel.** For 120 seconds after a poll, slack-dm refuses another `--as` identity on that channel,
  because two pollers would take each other's messages.
- **Uploads.** slack-dm copies the file to its upload directory, sends the copy to Slack with your text as the
  message, and deletes the copy.

## Tests

```bash
make test                                           # in Docker, as CI does
```

Without Docker (Linux, bash, GNU coreutils, python3):

```bash
python3 -m pip install pytest==8.3.3
python3 -m pytest -q -p no:cacheprovider tests      # about seven minutes
```

[docs/testing.md](docs/testing.md) describes the tests, how to write a new one, and the check in real Herdr after a
change to `orch`.

## Limitations

- orchplay runs on Linux only.
- A reply reaches the agent up to 30 seconds late, because slack-dm asks Slack every 30 seconds.
- slack-dm reads a reply in a thread only when you also send it to the channel ("Also send to #channel").
- One configuration serves one person.
- `orch retire` and `--load-handover` do not work with Codex yet.

## License

[MIT](LICENSE)
