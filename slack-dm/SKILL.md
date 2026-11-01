---
name: slack-dm
description: Report to the user over Slack and read their replies while they are away from the computer, in the bot's DM or in a channel of its own per agent; can start hours later and listen until a set time. Use when the user says they are leaving or away ("find me on Slack", "talk to me on Slack", "connect to Slack in X hours", "report in channel #X"). Works for agents other than Claude Code too.
---

# slack-dm: talk to the user over Slack

When the user is away from the terminal, report progress and receive their replies on Slack. Messages come from the
user's Slack bot, so their phone gets a push notification. Use it only after the user asked for it in this
conversation.

The default is the bot's DM with the user. When another agent already uses the DM, use a channel of your own
(`--channel`): each channel has its own state, so agents never take each other's messages.

## Commands

`slack-dm` is in this skill's directory (normally `~/.claude/skills/slack-dm/`).

```bash
S=~/.claude/skills/slack-dm/slack-dm
printf '%s' "text" | $S post        # one message, prefixed "#N [Claude Code · <current dir name>]"; prints "#N <ts>"
printf '%s' "note" | $S upload demo.mp4   # share a file (e.g. a demo video) with the note as its message; also numbered
$S poll                             # the user's new messages, once: one JSON line {"ts","text"} each
$S watch [--until "2026-10-14 20:45"] [--interval 30]   # poll until then, for a background watcher
$S channels                         # the channels the bot is in (id, name)
$S --channel C get <ts>             # one top-level message, read-only:
                                    # {"channel","ts","from_user","text","permalink"}; fails if there is none

# Options go before the command; SLACK_DM_CHANNEL / SLACK_DM_AS set them too
$S --channel '#proj-api' --as Codex post
```

- `--channel`: `dm` (default), a channel ID, or `#name`. The bot must already be in the channel (`channels` lists
  it). If it is not, ask the user to invite the bot in Slack; do not change the Slack app yourself. Messages in a
  channel mention the user, so their phone gets a notification.
- `--as`: the name in the prefix, default `Claude Code`. The prefix is `[<name> · <current dir name>]`. It is also
  the poller's identity: when another identity polled the same channel in the last 120 seconds, `poll` fails with
  `… is polling this channel`. Then use another channel; do not take this one over.
- Ask the user to reply as normal channel messages, not in threads: only top-level messages are read.
- `get <ts>` checks who wrote a message, e.g. before acting on a consent given in Slack: `from_user` is true only
  for a message the user wrote (the same test `poll` uses: their member ID and no `bot_id`). It changes no message
  number, read position or poller, so it works while another agent polls the channel.
- Write the questions in a message as `{N}.1`, `{N}.2`: `post` replaces `{N}` with the number of this message, so
  you never guess the next number.
- Delivery is "deliver, then mark read": a reply that was printed but not marked read (the link dropped) comes again
  on the next poll. Replies can come twice; they are never lost.
- If a command fails with a setup error (no user ID, no token), tell the user; the README of slack-dm explains the
  setup.

## Watching for replies

Claude Code: run `watch` with the Monitor tool; every output line is one event:

```
Monitor(command: "~/.claude/skills/slack-dm/slack-dm watch --until '<end time>'",
        description: "new Slack messages", timeout_ms: 1800000)
```

- Monitor runs at most 30 minutes. When it times out, **arm it again at once**, until the output says
  `SLACK WATCH END`.
- **Start watching as soon as you post a report**, even when the user only said "report to me". The user replies
  and asks follow-up questions on Slack; without a watcher nobody answers them.
- `SLACK POLL FAILING xN` = N failed polls in a row (network or host problem). A single failure prints nothing.
- When you stop, post a message that says you no longer read Slack.
- Other agents: if a background job only hands its output to the agent when it exits, a `watch` that runs until
  `--until` delivers nothing before then, and the user gets no answer. Use `watch --once --until '<end time>'`
  instead: it exits as soon as messages arrive; handle them, then start the same command again, until it prints
  `SLACK WATCH END`. No message is lost between runs (the state file remembers what was read). Without background
  jobs, call `poll` from time to time.

## Starting later ("connect in X hours, stay for Y hours")

Claude Code: create a one-time job with CronCreate (`recurring: false`, minute, hour, day and month fixed). Its
prompt says: use the slack-dm skill, post an online message, watch until <absolute end time>.

- CronCreate jobs live only in this session: **the terminal and Claude Code must stay open.** Tell the user.
- Jobs fire only while the REPL is idle. Write start and end as absolute times in the prompt, not "in 11 hours".
- **Confirm the absolute times first.** Voice input often garbles numbers ("eight and a half hours" can arrive as
  "half an hour"). Ask "online at X, offline at Y, right?" (AskUserQuestion), post the same question on Slack, and
  create the job only after the user confirms. Say the end time in the online message too.

## Message numbers

- `post` gives every message a number `#N`, counted per channel (the DM is one channel) from 1. The counter lives in
  the state file; the command prints `#N <ts>`, so you never count yourself.
- Number the questions in a message `N.1`, `N.2`, …; give options as A, B, C, D. The user can answer several
  messages in one reply, e.g. `20.3.A 21.1.B`. Map each answer back to its question before you act.
- Refer to earlier messages by number, e.g. "see #18".
- The number goes up only when the message was sent; a file lock keeps a post and a poll at the same time from
  losing a number.

## Writing messages

- Write in the language the user uses with you.
- Slack does not render Markdown tables: put tables in code blocks, use `•` for lists.
- Split long reports into several messages; start each with what it is (e.g. "[Progress 14:25]").
- Only messages from the configured user count as the user's words (`poll` prints only theirs).

## Notes

- **One poller per channel at a time**: two agents polling the same channel would take each other's messages. The
  script refuses a second identity (see `--as`); when refused, use another channel.
- When you need the user at the computer (to type a password, plug in a device), say so clearly in the message.
