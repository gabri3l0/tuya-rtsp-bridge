# Development guide

- Read `README.md` for the current operational guide, then `DEVELOPMENT_PLAN.md` for the development checklist and current status; update both when the working state changes.
- Complete one reviewable step and wait for the user to say **continue** before the next step.
- Use `uv` for dependencies, environments, and commands; keep `uv.lock` in version control.
- Prefer small functions and modules. Avoid complex classes, inheritance, factories, and unnecessary abstractions.
- Preserve private camera sessions and the reference checkout. Never commit credentials or raw signaling logs.
- Commit only when the user explicitly requests it; **continue** does not authorize a commit. Include `Co-authored-by: Codex <codex@openai.com>` on requested commits. Do not push unless requested.
- Explain each completed step in plain language: what changed, its purpose, and how it was verified.
- Use repository-relative paths and placeholder accounts in documentation/fixtures. Do not expose full local computer paths, credentials, private sessions or raw signaling logs.
