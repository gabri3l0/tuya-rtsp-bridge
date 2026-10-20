# Project workflow

- Read `README.md` for the current operational checkpoint, then `MIGRATION_PLAN.md` for detailed milestones/history; update both when the working state changes.
- Feature migration is stopped at the user's request after working HD video/audio checkpoint `937beb7`. Do not automatically resume incomplete milestones; act only within a new user request.
- Complete one reviewable step and wait for the user to say **continue** before the next step.
- Use `uv` for dependencies, environments, and commands; keep `uv.lock` in version control.
- Prefer small functions and modules. Avoid complex classes, inheritance, factories, and unnecessary abstractions.
- Preserve the Go reference checkout and private camera sessions. Never commit credentials or raw signaling logs.
- Commit only when the user explicitly requests it; **continue** does not authorize a commit. Include `Co-authored-by: Codex <codex@openai.com>` on requested commits. Do not push unless requested.
- Explain each completed step in plain language: what changed, its purpose, and how it was verified.

- Use repository-relative paths and placeholder accounts in documentation/fixtures. Do not expose full local computer paths, credentials, private sessions or raw signaling logs.
