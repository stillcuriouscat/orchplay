---
name: slack-dm
description: 'Report to the user over Slack and read their replies while they are away from the computer, in the bot''s DM or in a channel of its own per agent; can start hours later and listen until a set time. Use when the user says they are leaving or away ("find me on Slack", "talk to me on Slack", "connect to Slack in X hours", "report in channel #X"). Works for agents other than Claude Code too.'
---

# slack-dm: talk to the user over Slack

When the user is away from the terminal, report progress and receive their replies on Slack. Messages come from the
user's Slack bot, so their phone gets a push notification. Use it only after the user asked for it in this
conversation.

The default is the bot's DM with the user. When another agent already uses the DM, use a channel of your own
(`--channel`): each channel has its own state, so agents never take each other's messages.

## Commands

`slack-dm` is in this skill's directory (normally `~/.claude/skills/slack-dm/`).

Below, `$S` stands for `~/.claude/skills/slack-dm/slack-dm`. Write the path out in every command: an allow rule of Claude Code
does not see through a variable, and would ask.

```bash
printf '%s' "text" | $S post        # one message, prefixed "#N [Claude Code · <current dir name>]"; prints "#N <ts>"
printf '%s' "note" | $S upload demo.mp4   # share a file (e.g. a demo video) with the note as its message; also numbered
$S poll                             # the user's new messages, marked read: one JSON line {"ts","text"} each
$S watch [--until "2026-10-14 20:45"] [--interval 30] [--remind 600]
                                    # for a background watcher: one notice line while messages wait, no text,
                                    # nothing marked read
$S watch --once [--until "2026-10-14 20:45"]   # wait for messages, print them like poll, mark them read, exit
$S channels                         # the channels the bot is in: {"id","name","private"} per line
$S open                             # what still waits, worked out from the log without asking Slack: the
                                    # questions with no answer (number, day, first line with the A) B) lines
                                    # under it; oldest first) and the user's messages with no reply
$S close 20.1 [21 ...]              # take a question (or all of a message) off that list
$S unread [--min-age SEC]           # for a script: one "SLACK UNREAD …" line when messages wait, nothing marked read
$S --channel C get <ts>             # one message (top-level, or a thread reply also sent to the channel), read-only:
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
- A reply in a thread is read only when the user also sends it to the channel ("Also send to #channel"). Such a
  message has one more key, `reply_to`: `{"ts": the parent's ts, "number": "#264" (when the parent is a numbered
  message slack-dm posted, else null), "head": the first 40 characters of the parent ("[link]" for a link, "[file
  <name>]" when it is only a file)}`. **When a message has `reply_to`, it answers that message**; do not guess from
  the text alone. `get` shows it too.
- A message that answers numbered questions has one more key, `asked`: the messages that asked them, as posted. Read it
  before you act on an answer such as `20.1.A`.
- `get <ts>` checks who wrote a message, e.g. before acting on a consent given in Slack: `from_user` is true only
  for a message the user wrote (the same test `poll` uses: their member ID and no `bot_id`). It changes no message
  number, read position or poller, so it works while another agent polls the channel.
- Write the questions in a message as `{N}.1`, `{N}.2`: `post` replaces `{N}` with the number of this message, so
  you never guess the next number. `post` does not send a message that offers `A)` `B)` without such a number or
  the number of a question asked before. For a message that asks nothing, put `--no-question` before `post`.
- Delivery is "in your hands, then marked read". Only `poll` and `watch --once` mark messages read: they mark them
  after printing them, and you get their whole output when they end. A reply that was printed but not marked read
  (the link dropped) comes again on the next poll; one that could not be printed (the reader was gone) stays unread.
  Replies can come twice; they are never lost.
- A `watch` that keeps running prints no message text and marks none of the user's messages read. It prints
  `SLACK UNREAD <n> (oldest <time>), read them with: <poll command>`, and again every `--remind` seconds (default
  600, 0 for once) until they are read. Its output passes through pipes that can hold a line back, and a watcher
  can be killed at any time; a watch that marked messages read as soon as it printed them lost 7 replies in a day.
- If a command fails with a setup error (no user ID, no token), tell the user; the README of slack-dm explains the
  setup.

## Watching for replies

Claude Code: run `watch` with the Monitor tool; every output line is one event:

```
Monitor(command: "~/.claude/skills/slack-dm/slack-dm watch --until '<end time>'",
        description: "new Slack messages", timeout_ms: 1800000)
```

- On a `SLACK UNREAD …` event, **run the poll command at the end of that line at once**, as it is: it changes to
  the same directory and uses the same `--channel` and `--as`, so it polls as the same poller. Its output is the
  user's messages; they are marked read only then. Unread messages are not lost: the watch reminds you every 10
  minutes, and at once after you arm it again.
- Do not add `2>&1` or `| grep` to the Monitor command. Claude Code's shell runs its own ugrep for `grep`, which holds
  the last line in a pipe until the next one arrives (GNU grep does not). ssh warnings go to stderr and never become
  events anyway. If you must filter, use `command grep --line-buffered`.
- Monitor runs at most 30 minutes. When it times out, **arm it again at once**, until the output says
  `SLACK WATCH END`.
- **Start watching as soon as you post a report**, even when the user only said "report to me". The user replies
  and asks follow-up questions on Slack; without a watcher nobody answers them.
- `SLACK POLL FAILING xN` = N failed polls in a row (network or host problem). A single failure prints nothing.
- When you stop, post a message that says you no longer read Slack.
- Other agents: if a background job only hands its output to the agent when it exits, a `watch` that runs until
  `--until` delivers nothing before then, and the user gets no answer. Use `watch --once --until '<end time>'`
  instead: as soon as messages arrive it prints them like `poll`, marks them read and exits; handle them, then start
  the same command again, until it prints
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

- `post` gives every message a number `#N`, counted per channel (the DM is one channel, whether you name it `dm` or by
  its ID) from 1. The counter lives in the state file; the command prints `#N <ts>`, so you never count yourself.
- Number the questions in a message `N.1`, `N.2`, …, each at the start of its own line (`open` finds them there);
  give options as A, B, C, D. The user can answer several
  messages in one reply, e.g. `20.3.A 21.1.B`. Map each answer back to its question before you act.
- Refer to earlier messages by number, e.g. "see #18".
- `open` counts `20.1.A`, `20.1A`, `20.1 A`, `20A` and `20 A` as answers (a letter after a space only when
  punctuation, a number or the end of the line follows), and in the thread of a message also `A` (when it has one
  question) or `1A 2B`. It does not guess: **an answer in words stays open until you `close` it**; do the
  same for a question you withdraw or ask again under a new number. A message of the user stays listed until you
  post after reading it. `open` sees only what `poll` or `watch` has fetched, so `poll` first. To remind the
  user, post the lines of `open` again with their old numbers.
- A number is never used twice. When Slack refuses a message, its number is free again. When Slack's answer does
  not arrive (a timeout, a dropped connection), the post fails with `#N may have been posted; the next message is
  #N+1`: the user may have #N, so do not resend it as is. Check the channel or ask, and if you resend, the text gets
  the next number. A file lock keeps a post and a poll at the same time from losing a number.

## Writing messages

- Write in the language the user uses with you.
- Slack does not render Markdown tables: put tables in code blocks, use `•` for lists.
- Split long reports into several messages; start each with what it is (e.g. "[Progress 14:25]").
- Only messages from the configured user count as the user's words (`poll` prints only theirs).

## Notes

- **One poller per channel at a time**: two agents polling the same channel would take each other's messages. The
  script refuses a second identity (see `--as`); when refused, use another channel.
- When you need the user at the computer (to type a password, plug in a device), say so clearly in the message.
