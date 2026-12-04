---
name: claude-review
description: Run bounded Claude Code Review cycles on a GitHub PR, fixing findings until a fresh review of the current commit reports no Important issues. Use when the task includes a bot review loop before handing off a PR.
compatibility: Needs Claude Code Review enabled for the repository (Claude Team or Enterprise plan with the Claude GitHub App installed), an authenticated gh, and Python 3.9+.
---

# Claude review

Improve a pull request using [Claude Code Review](https://code.claude.com/docs/en/code-review).
Success means a fresh review of the current head commit with zero Important
findings and no unresolved Important threads. The review complements the
project's checks and your judgment; it does not approve or block the PR.

## Inputs

- PR number. Infer it from the current task when omitted.
- `--max-iterations N`, a positive integer, defaults to 2 review cycles.

Stay inside the user's authorization and task scope. A read-only review
request does not authorize code edits or posting comments. Keep your own
task's worktree and branch.

## What the review produces

- A check run named `Claude Code Review` on the head commit. Its conclusion is
  `neutral` when it finishes, so a passing check does not mean clean code.
- The last line of the check run's Details text holds the counts:
  `<!-- bughunter-severity: {"nit":1,"normal":2,"pre_existing":0} -->`.
  `normal` is the Important count.
- Inline review comments marked 🔴 Important, 🟡 Nit, or 🟣 Pre-existing.

## Start and wait

`REVIEW` is the absolute path to `scripts/claude_review.py` in this skill. Run
it from the target repository after pushing, with a new attempt file per cycle:

```bash
python3 "$REVIEW" start --repo OWNER/REPO --pr 123 \
  --output .artifacts/claude-review/attempt-1.json
python3 "$REVIEW" wait .artifacts/claude-review/attempt-1.json \
  --timeout 1800 --interval 30
```

`start` records the head commit and existing review runs, then posts one
top-level `@claude review` comment. That command reviews the whole PR, even
when the repository reviews every push automatically. It refuses to overwrite
an attempt file. If it fails after posting, inspect the PR before retrying and
run `wait` on the saved attempt instead of posting again.

`wait` only reads. It ignores runs on other commits, runs that started before
the trigger, and runs it saw at start. It returns `review_ready` with the
severity counts and `clean: true` when `normal` is 0. It stops with an error
if the head changes, the run fails, times out, or is skipped, or the severity
line is missing. The docs give no typical review time; the default wait is 30
minutes.

## Review cycle

1. Confirm the PR head, task ownership, and the iteration cap. Run the
   project's checks and push before triggering.
2. Start one attempt and wait for it. Do not trigger again while a run is
   queued or in progress.
3. Read every unresolved review thread from the bot, using the paginated
   query in [threads.md](references/threads.md). Check the author login on
   the threads in this PR rather than assuming one.
4. Finish when the review is `clean`, no unresolved Important threads remain,
   and the checks pass. Otherwise judge each Important finding in context.
   Fix valid ones within the task. For a false positive, reply on the thread
   with the reason and evidence; the next review reads replies and resolves
   threads it agrees are settled. Fix Nits when they are cheap and correct.
   Report Pre-existing findings as follow-up work instead of widening scope.
5. Run checks, commit only task files with explicit paths, and push. If
   nothing changed, do not start another cycle for the same commit.
6. Start a new attempt for the new head if the cap allows.

Stop at the cap, on a timeout or failed run, when Code Review is not enabled
for the repository, or when a finding needs a scope decision. Report the real
result. Do not raise the cap on your own or call a partial result complete.
Every triggered review counts toward the cap.

## Report

Give the PR URL, reviewed commit, number of cycles, final severity counts,
checks run, findings fixed, findings answered as false positives, and what
remains. Say plainly whether the run ended clean, capped, or timed out. Do
not merge unless asked.
