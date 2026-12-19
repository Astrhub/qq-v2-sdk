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

Run Pyright in the Python 3.10 dev environment with Node.js available. Keep the error baseline empty. The check and its `--update` option both reject new diagnostics.

To run file checks and Ruff on staged files, install [pre-commit](https://pre-commit.com/) and run `pre-commit install` in this checkout.

Use local fixtures for protocol tests. Never commit credentials or contact real bots in tests. Preserve string IDs, callback acknowledgement order, and the prohibition on automatic retries of ambiguous writes.

For API changes, include a focused regression test, update both READMEs and the relevant examples or reference docs, and describe the behavior change in `CHANGELOG.md` and `docs/changelog.zh.md`.

## Local performance checks

Run these scripts from the repository root with the SDK installed. To compare wheels, use the same scripts, Python version, dependencies, CPU allocation, and arguments in each environment. All traffic stays on loopback; the scripts use synthetic messages and test credentials.

```bash
python benchmarks/parse.py
python benchmarks/concurrent_http.py
python benchmarks/verify_webhook.py
python benchmarks/gateway.py
python benchmarks/media.py
python benchmarks/lifecycle.py --cycles 1000
python benchmarks/lifecycle.py --seconds 86400
```

The first five scripts accept positive `--warmup`, `--rounds` and `--count` values. Each timed round emits one JSON line with batch throughput and nearest-rank P50, P95 and P99 latencies in microseconds. The final round measures peak Python allocations separately. Compare the median of multiple rounds, and check delivery counts before interpreting timings.

- Parsing uses alternating group and C2C frames. Dispatch includes parsing; fan-out waits for two listeners to receive the same model.
- HTTP uses 12 workers and six request slots. Each batch refreshes the token once. Time to send includes queueing and token acquisition.
- Webhook verification uses pre-signed inputs. A duplicate operation covers four concurrent requests and one delivery.
- Each heartbeat measurement holds the first of eight dispatches and checks the last accepted sequence. Throughput includes draining the burst.
- Media sends use 128 KiB per file. Each cached batch starts cold and reuses the first upload for subsequent sends.

The lifecycle check either reopens the server for each event or keeps it running at one event per second. It submits two identical signed requests per event and checks for one reply before acknowledgement. It reports task counts, scheduling lag, and, on Linux, resident memory and open file descriptors.
## Protocol diff

```bash
python tools/protocol_diff.py path/to/api-v2 --previous path/to/old-api-v2
```

Point the tool at a local Markdown snapshot of the QQ Bot API v2 docs. It reads the tables in `autogen/api` and `autogen/event`, route declarations in `openapi/` and `server-inter/`, event lists and headings in `server-inter/channel/`, and subscription bits in `dev-prepare/event-emit/payload.md`.

The JSON report lists SDK entries missing from the snapshot under `undocumented_http` and `undocumented_events`. Absence does not imply removal. `intent_changes` compares only explicitly documented bits. Use `--previous` to list added, removed, and changed pages, then review fields, permissions, and error codes manually. The command exits with `0` even if it finds differences, or `2` for invalid input. Malformed intent declarations invalidate the snapshot instead of inheriting the preceding bit.
