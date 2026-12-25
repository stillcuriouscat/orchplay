---
name: orch
description: The orchestrator's tool for coding agents in Herdr - one command to see every agent's state, dispatch work (open a tab, start Claude Code / Codex / omp, send the task), send follow-ups, collect results (and post them to Slack), and retire agents with a handoff. Use when the orchestrator dispatches work, checks on agents or collects results. Needs HERDR_ENV=1.
---

# orch: dispatch work in Herdr and collect the results

`orch` is a thin script around the `herdr` CLI (Python standard library only). The fixed steps live in the script;
each call only gives what changes (project, name, task).

Below, `$O` stands for `~/.claude/skills/orch/orch`. Write the path out in every command: an allow rule of Claude Code
does not see through a variable, and would ask.

```bash
$O status [--json]                    # every agent: state, pane, name, kind, workspace, title; blocked first
$O dispatch --project ~/code/X --name x-fix --prompt "task"      # or --prompt-file F
    # more dispatch options: --kind claude|codex|omp, --model M, --effort low|medium|high|xhigh|max,
    # --agent-arg=<flag> (repeatable), --no-footer, --load-handover
$O prompt x-fix "follow-up"           # another task for a running agent
$O collect x-fix [y-fix ...] [--slack] [--timeout SEC] [--lines N]
$O ctx x-fix                          # the agent's context usage (a percentage)
$O retire x-fix [--timeout SEC]       # /handoff -> check the new HANDOVER file -> close the agent's pane
$O git ~/code/X log --oneline -5      # look at a repository here: log, status, diff or show; nothing that writes
$O --machine LABEL <any of the above> # the same for agents on a machine saved in Herdr (`herdr machine list`)
```

## Agent lifecycle

Rule: **one new agent per new piece of work.** When an agent is done:

| Situation | Do |
|---|---|
| New work, **unrelated** to what the old agent did | `orch retire old` -> `orch dispatch` a new one |
| **Related** work, but `orch ctx old` > 50 | `orch retire old` -> `orch dispatch --load-handover ...` (the new agent first reads the handoff just written) |
| **Related** work and `orch ctx old` <= 50 | `orch prompt old "new work"`, in the same session |
| No new work | `orch retire old` |

- Whether work is related is the orchestrator's call; the script only does the fixed steps.
- `retire` is careful:
  - It refuses an agent that is still working. For one that already waits for the user it prints the screen, leaves
    it open and exits 2.
  - When `/handoff` needs the user's approval (global memory or permissions), the agent stops at the question.
    `retire` then exits 2, leaves the agent open and prints its screen: pass the question on to the user.
  - Without a new `handoffs/HANDOVER_*.md` from this run it also leaves the agent open.
- `retire` and `--load-handover` run the skills `handoff` and `load-handover`, which are in this repository next to
  `orch/`. `handoff` writes `handoffs/HANDOVER_*.md` in the project. omp runs them as `/skill:handoff` and
  `/skill:load-handover` (omp's own `/handoff` only compacts the session in place and writes no file). Codex has no
  way to run them yet; the script refuses, and you handle that agent by hand.
- Retire only the agents you dispatched (they are in `dispatch.jsonl`); touch other agents only when the user says so.

## What dispatch does

1. Finds the project's workspace (by `checkout_path`, then by a pane's cwd). If there is one, it opens a new tab in
   it; if not, it creates a workspace for the project directory.
2. Starts the agent: Claude Code by default, with `--model`/`--effort` from `ORCH_CLAUDE_MODEL`/`ORCH_CLAUDE_EFFORT`
   when they are set. What the user asks for wins:
   - `--model` / `--effort` apply to Claude only.
   - Codex and omp: `--kind codex|omp`, their own flags with `--agent-arg=<flag>` (repeatable).
3. On the first start in a folder, Claude asks whether to trust it. The script accepts only for projects inside
   `ORCH_TRUSTED_DIRS` (default `~/code`); anywhere else it stops for a human.
4. Sends the task with a rules footer appended (`prompts/footer.txt`, or the file in `ORCH_FOOTER_FILE`). Leave it
   out with `--no-footer`.
5. Adds the agent to `dispatch.jsonl` after sending the task, or after typing a Claude Code message that it could not
   confirm (exit code 3). The agent stays open on exit code 3 and is still listed in `dispatch.jsonl`. The error says
   which case it is:
   - The task is still in the input box: press Enter in that pane. Do not send it again.
   - It is not in the input box: read the screen with `herdr agent read <name>`, and send the task again only if there
     is no trace of it there. A command that Claude handles itself, such as `/rename`, also ends with exit code 3
     (not `/clear`: it is taken when the conversation is gone from the screen).
   - `/load-handover` was not taken: the task was not sent. Check that the skill is linked, then use `orch prompt`.

## Pitfalls

- **Right after a prompt, the agent still shows its previous state** (idle, or done from the last turn). A
  `herdr agent wait` at that moment returns at once, and `collect` gets the old answer. `orch dispatch/prompt` wait
  until `state_change_seq` changes, so send follow-ups with `orch prompt`, not a bare `herdr agent prompt`.
- A follow-up to an agent that is working goes into its current turn, and its state does not change for it. So
  `orch prompt` sends it without waiting and prints "delivered while it was working".
- `orch prompt` types nothing into a Claude Code whose input box holds text that was not sent (the user's half-typed
  words would go in with yours): it says so and ends with status 1.
- If Claude leaves the task in its input box, `orch dispatch/prompt` presses Enter again. It never types the task twice.
  At 60 seconds without proof that Claude took it, the command exits 3. Check `herdr agent read <name>`.
- `collect` reads the last 400 rows and keeps only what is between the last prompt and the input box. On a short
  transcript the last rows are blank, so reading only the last N rows finds nothing.
- A read can leave Claude Code's view scrolled up (`N new messages (ctrl+End) ↓` above the input box); then every
  read shows an older answer. `collect` sends ctrl+End once to an idle or done agent and reads again. A working or
  blocked agent, or a pane you are looking at, gets no key; the summary then says the text may be old.
- A blocked agent's screen can only be read as it is (`--source visible`). When you see a question, find out what it
  asks; if it is not yours to answer, pass it on to the user.
- On a flaky network Claude ends a turn early with "API Error: Connection lost mid-response", and Herdr shows done.
  `collect` then sends "continue from where it stopped" (`prompts/resume.txt`), at most 3 times.
- Claude can run `/load-handover` as a background agent (`◯ load-handover  Reading …` under the input box) while
  the main screen looks idle. `dispatch --load-handover` waits until that row is gone before it sends the task. After
  5 minutes it sends the task anyway.
- `collect --slack` posts each summary as a code block to `ORCH_SLACK_CHANNEL` (default `#orchestrator`) with the
  slack-dm skill.
- An agent saying it is done is not proof. Check the result yourself before you report: service state, git log, curl.

## Other machines (`--machine`)

- Save the machine in Herdr first (`herdr machine list` shows the labels).
- `--project` is an absolute path on that machine.
- `retire` checks the handoff file over ssh to the machine's target.
- Folder trust on that machine: an `ORCH_TRUSTED_DIRS` entry `~/code` matches `/home/<any user>/code/`.
