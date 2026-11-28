# Security Policy

## Reporting a Vulnerability

Please report security issues privately via [GitHub Security Advisories](https://github.com/HiItsRage/orriven/security/advisories/new) instead of opening a public issue.

Include:
- Steps to reproduce or a minimal proof of concept
- Affected version (`orriven --version`) and OS
- Potential impact (e.g., workspace path containment escape, credential exposure, or script sandbox bypass)

## Scope Notes

- Orriven stores user API keys and tokens locally under `~/.orriven/.env` (or `$ORRIVEN_HOME/.env`).
- Never commit `.env`, `~/.orriven/`, or provider tokens in pull requests or issues.
- Subprocesses spawned by agent workspace tools strip configured LLM API keys (`scrubbed_env`) and enforce workspace path containment (`PathJail` / `safe_workspace_path`).
