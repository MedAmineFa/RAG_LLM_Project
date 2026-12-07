from __future__ import annotations

import statistics


def latency_stats(latencies_ms: list[float]) -> dict[str, float]:
    if not latencies_ms:
        return {"latency_avg_ms": 0.0, "latency_p95_ms": 0.0}
    ordered = sorted(latencies_ms)
    p95_index = min(len(ordered) - 1, int(0.95 * len(ordered)))
    return {
        "latency_avg_ms": statistics.mean(ordered),
        "latency_p95_ms": ordered[p95_index],
    }


if __name__ == "__main__":
    data = [100, 110, 120, 130, 900]
    print(latency_stats(data)) 
