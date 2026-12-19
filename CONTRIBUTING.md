# Contributing

Use Python 3.10 or later. In a virtual environment, run:

```bash
python -m pip install -e ".[dev,docs]" build
pytest -q
ruff check
ruff format --check
python tools/check_pyright.py
mkdocs build --strict
python -m build
```

Pyright runs in the Python 3.10 dev environment and requires Node.js. Run `python tools/check_pyright.py --update` only when the baseline should be tightened after verifying that existing diagnostics were reduced; new diagnostics are never accepted automatically.

To run file checks and Ruff on staged files, install [pre-commit](https://pre-commit.com/) and run `pre-commit install` in this checkout.

Use local fixtures for protocol tests. Never commit credentials or contact real bots in tests. Preserve string IDs, callback acknowledgement order, and the prohibition on automatic retries of ambiguous writes.

For API changes, include a focused regression test, update both READMEs and the relevant examples or reference docs, and describe the behavior change in `CHANGELOG.md` and `docs/changelog.zh.md`.

## Protocol diff

```bash
python tools/protocol_diff.py path/to/api-v2 --previous path/to/old-api-v2
```

Point the tool at a local Markdown snapshot of the QQ Bot API v2 docs. It reads the tables in `autogen/api` and `autogen/event`, route declarations in `openapi/` and `server-inter/`, event lists and headings in `server-inter/channel/`, and subscription bits in `dev-prepare/event-emit/payload.md`.

The JSON report lists SDK entries missing from the snapshot under `undocumented_http` and `undocumented_events`. Absence does not imply removal. `intent_changes` compares only explicitly documented bits. Use `--previous` to list added, removed, and changed pages, then review fields, permissions, and error codes manually. The command exits with `0` even if it finds differences, or `2` for invalid input. Malformed intent declarations invalidate the snapshot instead of inheriting the preceding bit.
