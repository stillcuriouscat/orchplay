# Troubleshooting

What the error messages mean and what to do. Each message is quoted as the scripts print it; `<...>` stands for the
part that changes.

## Install

| Message | Cause and fix |
|---|---|
| `ln: failed to create symbolic link '<path>': File exists` | You already have a skill with that name. To keep your own `handoff` or `load-handover`, leave out its line. Your `handoff` must write `handoffs/HANDOVER_*.md` in the project and ask no questions. Your `load-handover` must read that file and finish within 5 minutes; after that `orch` sends the task anyway. |

## slack-dm

Errors from `slack_dm.py` come from the machine that runs it: yours, or `SLACK_DM_HOST` when that is set. Settings
named here are read on that machine. For the usual setup mistakes, the line under the error says what to do.

| Message | Cause and fix |
|---|---|
| `SLACK_DM_USER is not set: put the human's Slack member ID in <file> ...` | Add `SLACK_DM_USER=<your member ID>` to `~/.config/slack-dm/config` on the machine that runs `slack_dm.py` (see the README, "Store the token and your member ID"). |
| `no Slack bot token: put it in <path> (chmod 600) or set SLACK_DM_TOKEN_CMD` | Store the `xoxb-…` token in that file, or set `SLACK_DM_TOKEN_CMD` to a command that prints it. |
| `the Slack bot token is empty` | The token file, or the output of `SLACK_DM_TOKEN_CMD`, is empty. |
| `SLACK_DM_TOKEN_CMD exited with <n>` | Run the command by hand to see why it fails. |
| `SLACK_DM_TOKEN_CMD did not finish within 30 s` | The command waits for something, often a password manager asking for a passphrase. Unlock it, or use the token file. |
| `chat.postMessage: not_in_channel`, `conversations.history: channel_not_found` | The bot is not in that channel. Invite it in Slack (`/invite @slack-dm`). |
| `conversations.open: user_not_found` | `SLACK_DM_USER` is not a member ID of your workspace. Copy it again. |
| `<Slack's error>` then `#<n> may have been posted; the next message is #<n+1>` | Slack's answer to a post or upload did not arrive (timeout, dropped connection, a 5xx). Slack may have posted it, so its number is not given out again. Look in the channel before resending. |
| `<method>: missing_scope` | The Slack app lacks a scope; compare it with the manifest in the README and reinstall the app. |
| `<method>: invalid_auth` / `not_authed` | The token is wrong or was revoked. |
| `<method>: ratelimited` | Slack's rate limit (HTTP 429). Poll less often (`watch --interval`). An app that you distribute to other workspaces without a Slack Marketplace listing may read a channel only once a minute, 15 messages at a time; an app installed only in your own workspace can poll every 30 s. |
| `<method>: HTTP <code> <reason>`, `file upload: HTTP <code> <reason>` | Slack answered with an HTTP error and no Slack error name. A 5xx is Slack's side; try again later. |
| `<method>: <network error>` (e.g. `timed out`, `[Errno -2] Name or service not known`) | No answer from Slack: check the network of the machine that runs `slack_dm.py`. |
| `the bot is not in #<name>; ...` | `--channel '#name'` names a channel the bot is not a member of. `slack-dm channels` lists the ones it is in. |
| `<name> is polling this channel; use another channel (...)` | Another `--as` identity polled this channel in the last 120 seconds. Give each agent its own channel. If that agent is gone, wait two minutes. |
| `no such file: <path>` (exit code 2) | `upload` got a path that does not exist. |
| `unexpected argument after <command>: <arg> (...)` (exit code 2) | Options such as `--channel` and `--as` go before the command: `slack-dm --channel C post`, not `slack-dm post --channel C`. |
| `not sent: the message offers A) B) but has no question number, ...` | Write each question as `{N}.1`, `{N}.2`, ... so the answer can name it. A message that asks nothing: `slack-dm --no-question post`. |
| `no message <ts> in <channel>` | `get` found no top-level message with that ts in that channel. |
| `no question <n.k>` | `close` got a number that no message in this channel used for a question, so it closed nothing. |
| `nothing posted or polled in #<name> yet; ...` | `open` and `close` do not ask Slack, so they know a `#name` only after a `post` or `poll` with that name. For a log from before, use the channel ID. |
| `SLACK POLL FAILING x<n>: <error>` (from `watch`) | The 3rd failed poll in a row, then every 20th. The watch keeps trying; the error says why. |

What the scopes in the manifest are for:

| Scope | Used for |
|---|---|
| `chat:write` | posting messages |
| `im:write` | opening the bot's DM with you |
| `im:history` | reading your replies in that DM |
| `channels:read`, `groups:read` | `slack-dm channels` and `--channel '#name'` |
| `channels:history`, `groups:history` | reading replies in public and private channels |
| `files:write` | `slack-dm upload` |

Over ssh (`SLACK_DM_HOST` set), `ssh` must work without a prompt: try
`ssh -o BatchMode=yes <host> python3 --version`. A host key or password prompt makes every call fail.

Where to look: `~/.local/state/slack-dm/dm.log` (on the machine that runs `slack_dm.py`) has one JSON line per
message sent or received.

## orch

| Message | Cause and fix |
|---|---|
| `herdr not found on PATH: ...` | Herdr is not installed, or not in `PATH`. Install Herdr TUI from <https://herdr.dev/tui/>; the Herdr desktop app is another program and has no `herdr` command. |
| `<file>: No such file or directory` | A file orch reads is missing, e.g. the one given to `dispatch --prompt-file`. |
| `herdr <verb> failed: <herdr's message>` | Herdr refused the call. Run `herdr` by hand; is the Herdr server running, and with `--machine`, is that machine reachable? |
| `give the task with --prompt or --prompt-file` | `dispatch` needs a task. |
| `--project must be an absolute path on the target machine` | With `--machine`, `--project` is a path on that machine and is not resolved locally. |
| `--model/--effort only map to claude flags; ...` | For Codex or omp, pass their own flags with `--agent-arg`. |
| `agent start failed: <message>` | Herdr could not start the agent in the new pane: is the agent installed there? The pane stays open. |
| `<name> asks to trust <dir>; answer it by hand in pane <pane>` | The project is outside `ORCH_TRUSTED_DIRS`, or the agent is not Claude Code. Answer the question in that pane, or add the directory to `ORCH_TRUSTED_DIRS`. With `--machine`, `~` in that setting matches `/home/<user>` only. |
| `<name> is blocked at startup on something other than folder trust; ...` | The agent asks something at startup that orch does not answer. Look at it with `herdr pane read <pane>`. |
| `no known way to run the <skill> skill in <kind>; ...` | `--load-handover` and `retire` work for Claude Code and omp only. |
| `warning: <name> has not reacted to the task after 60 s; ...` | The task was typed but the agent's state did not change. Check the agent with `herdr agent read <name>`. |
| `<name>: the task was typed and is still in the input box ...` (exit code 3) | Claude Code did not take it. The agent stays open. Press Enter in that pane. Do not send the task again. |
| `<name>: the task was typed, but it was not seen taken ..., and it is not in the input box ...` (exit code 3) | The agent stays open. Check `herdr agent read <name>`, and send the task again only if there is no trace of it there. A command that Claude handles itself, such as `/rename`, ends this way too (not `/clear`, which is taken when the conversation is gone from the screen). |
| `<name>: /load-handover was not seen taken, so the task was not sent. ...` (exit code 3) | Check that `load-handover` is linked into `~/.claude/skills/` on the machine where the agent runs (README, Install) and look at the agent's screen. Then send the task with `orch prompt <name> "..."`. `orch prompt` does not add the rules footer. |
| `no context usage on <name>'s screen` | `ctx` did not find a context-usage line; the agent's status line may be off or have a new layout. `orch` reads the agents' screens, so an update of Claude Code or omp that changes the screen can break `ctx` and `collect`. |
| `<name> is still working; retire it after it settles` | `retire` only closes settled agents. |
| `<name> is still working <n> s after /handoff; it stays open, ...` | `/handoff` was still running when `retire --timeout` ran out (default 900 s); it may have written the file and still be committing. Let it finish, then retire again, or give a longer `--timeout`. |
| `<name> is waiting for the user; it stays open:` (exit code 2) | The agent already stood at a question, such as a permission prompt, when you retired it. Answer it in the pane, let it finish, then retire again. |
| `<name> is waiting for the user during /handoff; it stays open:` (exit code 2) | `/handoff` asks a question; answer it in the pane, then retire again. |
| `no new handoff file under <dir>/handoffs; <name> stays open` | The `handoff` skill did not write `handoffs/HANDOVER_*.md` in the project after `retire` sent it. Check that the skill is linked into `~/.claude/skills/` (README, Install). A file written before that (another agent's, or an earlier one) does not count. With `--machine`, the file's time is compared with this machine's clock, so the two clocks must agree (NTP). |
| `<name>: herdr <verb> failed: <herdr's message>` (from `collect`) | Herdr could not answer for that agent: a typo in the name, or its pane was closed. The other agents' summaries are still printed; `collect` then ends with `<n> of <m> agents not collected` and exit code 1. `herdr agent list` shows the names. |
| `posting <name>'s summary to <channel> failed: <slack-dm's message>` | `collect --slack` could not post that summary; the message is slack-dm's own (see the slack-dm table above). Every summary is still printed. |
| `<n> of <m> summaries not posted to <channel>` (exit code 1) | The last line after one or more failed posts above. Fix the cause, then post again with `orch collect ... --slack`. |
| `no saved Herdr machine '<label>'; ...` | `retire --machine` could not find that label or id in `herdr machine list`, so it cannot check the handoff file over ssh. The agent stays open; retire again with a label from that list. |

Where to look: `~/.local/state/orchestrator/dispatch.jsonl` has one JSON line per dispatch.

## orch-tick

`orch-tick` prints nothing; it writes to `~/.local/state/orchestrator/tick.log` (or `$ORCH_STATE_DIR/tick.log`),
one `tick=` line per run and then `delivered` or `FAILED` with herdr's output. A failed delivery also shows a
desktop notification and ends with exit status 1 (cron mails that run if `MAILTO` is set); a delivered one exits 0. Under cron, `PATH` is short: `orch-tick` adds `~/.local/bin` and `/usr/local/bin`, so install
`herdr` in one of those or set `PATH` in the crontab.
