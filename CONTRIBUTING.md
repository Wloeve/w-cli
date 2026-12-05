# Contributing to W-cli

Thank you for contributing to **W-cli**!

## Development Setup

```bash
git clone https://github.com/Wloeve/w-cli.git
cd w-cli
uv sync --extra dev --no-editable
```

## Checks Before Opening a PR

```bash
.venv/bin/ruff check src tests
.venv/bin/pytest -v
```

Please keep UI widgets pure-canvas (`#000000`) in line with the Antigravity CLI aesthetic, avoid machine-specific paths, and include tests for new parsers, config options, or TUI flows.
