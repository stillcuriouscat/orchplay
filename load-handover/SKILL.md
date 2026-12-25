---
name: load-handover
description: Read the newest handoffs/HANDOVER_*.md of the project (or the file you name), check it against git, and say what to do next. Changes no files. `orch dispatch --load-handover` runs it before it sends the task.
argument-hint: "[handoff file]"
disable-model-invocation: true
---

# load-handover: go on where the last agent stopped

Read only. Do not change, create or delete any file. Do not ask a question, because `orch dispatch --load-handover`
sends the task when you have finished.

Open files with the Read tool. In the shell, use only the commands in this file, as they are written. You are already
in the project: no `git -C`, no `cd`, no loops, shell variables or scripts. Another command can stop at a permission
question, and nobody may be there to answer it.

## 1. Read the handoff

Argument: `$ARGUMENTS`

If the argument is a file path, read that file. If it is empty, read the newest handoff of this project. The file
name carries the time, so the newest one is the last line of:

```bash
ls handoffs/HANDOVER_*.md | tail -1
```

No such file: say so and stop.

## 2. Check it against the repository

```bash
git status --short
git branch --show-current
git rev-parse --short HEAD
git log --oneline -10
```

The handoff can be out of date. Compare the branch, HEAD, the files that are not committed, and what it calls done
or not done with what the log and the files show. If HEAD moved, list the new commits
(`git log --oneline <HEAD in the handoff>..HEAD`). Files under `handoffs/` do not count as a difference.

## 3. Report and stop

In a few lines:

- the handoff file you read
- what does not match the repository, or that everything matches
- decisions that wait for the user, if there are any
- the next step

Then stop. Do not start the work until you are told to.
