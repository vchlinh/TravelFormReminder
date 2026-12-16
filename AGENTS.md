# Coding style

- Write the smallest readable change that meets the request and preserves existing behavior.
- Prefer direct code and existing library features. Add helpers, classes, or interfaces when they simplify the code in use.
- Keep basic validation and one clear error path when it is enough. Group related code and tests in existing files when that makes them easier to find.

## Project progress

- Update `PROGRESS.md` in the same patch when a change affects a feature, milestone, benchmark, or known limitation.
- Revise the relevant section to reflect what changed, what was verified, and what remains open. Record test and benchmark results only when run, and keep historical comparisons intact.
- Skip progress updates for changes that leave project status unchanged.
