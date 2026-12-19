"""Measure elapsed time separately from traced allocations."""

import argparse
import json
import time
import tracemalloc
from collections.abc import Awaitable, Callable


def _positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def arguments(default_count: int) -> argparse.Namespace:
    """Select the warmup size, number of timed rounds and batch size."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=_positive, default=default_count)
    parser.add_argument("--warmup", type=_positive, default=50)
    parser.add_argument("--rounds", type=_positive, default=5)
    return parser.parse_args()


async def measure(
    name: str,
    args: argparse.Namespace,
    run: Callable[[int, Callable[[float], None]], Awaitable[dict]],
) -> None:
    """Time complete batches and report nearest-rank latencies per operation."""
    samples: list[float] = []
    completed = 0

    def count_only(elapsed: float) -> None:
        nonlocal completed
        completed += 1

    def percentile(p: int) -> float:
        rank = (p * len(samples) + 99) // 100
        return samples[rank - 1] * 1_000_000

    await run(args.warmup, count_only)
    if completed != args.warmup:
        raise RuntimeError(f"{name}: incomplete warmup")
    for index in range(1, args.rounds + 1):
        start = time.perf_counter()
        extras = await run(args.count, samples.append)
        seconds = time.perf_counter() - start
        if len(samples) != args.count:
            raise RuntimeError(f"{name}: expected {args.count}, got {len(samples)}")
        samples.sort()
        result = {
            "name": name,
            "round": index,
            "count": args.count,
            "seconds": seconds,
            "ops_s": args.count / seconds,
            "p50_us": percentile(50),
            "p95_us": percentile(95),
            "p99_us": percentile(99),
            **extras,
        }
        print(json.dumps(result), flush=True)
        samples.clear()

    completed = 0
    tracemalloc.start()
    try:
        extras = await run(args.count, count_only)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    if completed != args.count:
        raise RuntimeError(f"{name}: incomplete memory round")
    result = {"name": name, "count": completed, "peak_bytes": peak, **extras}
    print(json.dumps(result), flush=True)
