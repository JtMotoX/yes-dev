# YesDev

- Start each change on a new branch from `main` in this checkout. Do not create another clone or worktree.
- Preserve existing browser support and settings unless explicitly asked to change them.
- Run the relevant tests in `tests/README.md` and report any failures or skipped checks.
- Leave changes uncommitted for live review. Do not commit, merge, or push until asked.
- Treat “go live,” “do the merge,” or “push to main” as approval for the entire workflow: commit only the reviewed changes on the branch, squash-merge into `main`, push `main`, verify GitHub matches, then delete the merged branch. No separate approvals needed.
- Honor narrower requests like “commit only” or “just switch branches.” If a step fails, keep the branch and report where you stopped.
- Push only to `JtMotoX/yes-dev`. Do not open upstream PRs.
