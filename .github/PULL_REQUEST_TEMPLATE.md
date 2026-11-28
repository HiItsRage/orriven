## Summary

Describe what changed and why.

## Checks

- [ ] `uv run ruff check src tests scripts`
- [ ] `uv run pyright`
- [ ] `uv run pytest -v --tb=short`
- [ ] Frontend checks if `web/` changed (`npm --prefix web test`, `npm --prefix web run lint`, `uv run python scripts/sync_static_ui.py`)
