# Contributing

Use Python 3.10 or later. In a virtual environment, run:

~~~bash
python -m pip install -e ".[dev,docs]" build
pytest -q
ruff check
ruff format --check
python tools/check_pyright.py
mkdocs build --strict
python -m build
~~~

Pyright runs in the Python 3.10 dev environment and requires Node.js. Run `python tools/check_pyright.py --update` only when the baseline should be tightened after verifying that existing diagnostics were reduced; new diagnostics are never accepted automatically.

To run file checks and Ruff on staged files, install [pre-commit](https://pre-commit.com/) and run `pre-commit install` in this checkout.

Use local fixtures for protocol tests. Never commit credentials or contact real bots in tests. Preserve string IDs, callback acknowledgement order and the prohibition on automatic retries of ambiguous writes.

For API changes, include a focused regression test, update both READMEs and the relevant examples or reference docs, and describe the behavior change in CHANGELOG.md.
