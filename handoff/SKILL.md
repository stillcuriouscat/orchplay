---
name: handoff
description: Write down where the work stands (done, not done, next steps) in handoffs/HANDOVER_<time>.md in the project, for the next agent. Never asks a question. `orch retire` runs it before it closes an agent.
disable-model-invocation: true
allowed-tools: Bash(date *), Edit(handoffs/**)
---

# handoff: write down where the work stands

Write one new file in the project. A new agent that knows nothing about this session reads it and goes on with the
work.

**Never ask a question and never wait for an answer.** `orch retire` waits for you to finish, and a question leaves
the agent open. If something is unclear, say so in the file and go on. If the user has to decide something, put it
in the file.

Write only this one file. Do not commit, do not change other files, do not start more work.

## 1. Check the facts

Do not write from memory. Open files with the Read tool. In the shell, use only the commands in this file, as they
are written: no loops, shell variables or scripts. Another command can stop at a permission question, and then
`orch retire` cannot close the agent.

Run:

```bash
git status --short
git branch --show-current
git log --oneline -10
git rev-parse --short HEAD
```

Read the files you are not sure about. For tests, give the last result you really saw, and say if files changed
after it. If you did not run them, write "not run". Do not run them again only for the handoff.

## 2. Read the last handoff

```bash
ls handoffs/HANDOVER_*.md | tail -1
```

If there is one, read that file. Keep what it lists as not done, as a next step or as a decision in your file,
unless this session or the repository shows that it is done or no longer wanted. Do this also when your own work was
about something else, because the next agent reads only the newest file.

## 3. Get the file name

```bash
date +handoffs/HANDOVER_%Y-%m-%d_%H-%M-%S.md
```

This path, `handoffs/HANDOVER_<YYYY-MM-DD_HH-MM-SS>.md`, is inside the project directory: the one this session
started in (`orch retire` looks there), not a subdirectory you moved into.

## 4. Write the file

At most 60 lines. Write for a reader who was not here. Give full names and paths, and do not write "it" or "the
fix" without saying which one. Never write secrets, such as tokens or keys, into the file.

If 60 lines are not enough, leave out "Done" first, keep one line for each open item, and give the path of the last
handoff, which has the details.

```markdown
# Handoff <YYYY-MM-DD HH:MM:SS>

## Done
- ...

## Not done
- ...

## Next steps
1. <the first thing to do>
2. ...

## Decisions for the user
None

## How to check
- Tests: `<command>` -> <last result, or "not run">
- Branch: <branch>
- HEAD: <short hash> <subject>
- Not committed: <files outside handoffs/, or "nothing">
```

- Write "None" in a section with nothing in it.
- Not a git repository: write that in place of the branch and HEAD lines.

Then answer with one line: the path of the file.
