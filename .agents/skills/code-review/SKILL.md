---
name: code-review
description: Review MIMI code changes for correctness, security, regressions and missing tests. Use for a local code review, pre-commit review or review of a supplied diff.
license: MIT
---

# MIMI code review

Adapted from ECC's local code-review command and reviewer instructions.
ECC revision e9d7b7fea. See ../ECC-LICENSE.txt.

## Gather

Use the requested files or diff. For a local review, inspect `git status --short`,
`git diff HEAD --stat`, and `git diff HEAD -- <paths>`. Include staged and
unstaged changes and relevant new files. Keep credentials and personal data
out of reports. Read surrounding functions, callers and tests before drawing conclusions.

## Review

- Check correctness, failure paths, data loss, unsafe input handling, secret
  exposure, and changes to stored configuration or compatibility.
- Trace GUI changes through the Qt event loop, focus, native mouse delivery,
  renderer lifetime and shutdown. For browser changes check the Python bridge
  and its JavaScript consumers together.
- Look for missing regression coverage. Run relevant pytest or Playwright tests
  where feasible and check the diff for whitespace errors with `git diff --check`.
- Leave files intact during review. Keep findings local to this conversation.

## Report

Lead with concrete findings ordered by severity (critical, high, medium, low).
Give file and line, triggering conditions, impact and a proposed fix for each.
Call out any blockers and missing verification. If the review is clean, say so
and list checks run and remaining coverage gaps.
