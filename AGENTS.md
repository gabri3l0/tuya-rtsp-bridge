# Project workflow

- Read `MIGRATION_PLAN.md` before working; update its checkpoint and session log before stopping.
- Complete one reviewable step and wait for the user to say **continue** before the next step.
- Use `uv` for dependencies, environments, and commands; keep `uv.lock` in version control.
- Prefer small functions and modules. Avoid complex classes, inheritance, factories, and unnecessary abstractions.
- Preserve the Go reference checkout and private camera sessions. Never commit credentials or raw signaling logs.
- Commit only when the user explicitly requests it; **continue** does not authorize a commit. Include `Co-authored-by: Codex <codex@openai.com>` on requested commits. Do not push unless requested.
- Explain each completed step in plain language: what changed, its purpose, and how it was verified.
