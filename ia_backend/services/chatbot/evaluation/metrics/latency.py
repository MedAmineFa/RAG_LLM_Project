"""
Latency (average and p95)
=========================
Question it answers:  "How long does retrieval take, and what does each upgrade cost?"

- average : mean time per query, in milliseconds.
- p95     : the time under which 95% of queries finish. It shows the SLOW cases that the
            average hides (for example a first request that loads a model).

Better quality usually costs time: hybrid runs two searches, the reranker runs a
cross-encoder on ~20 chunks. Latency tells you whether the quality gain is worth it.

Example: [100, 110, 120, 130, 900] ms -> average = 272 ms, p95 = 900 ms
         (one slow query barely moves the average but dominates the p95).

Location: services/chatbot/evaluation/metrics/latency.py
"""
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
    print(latency_stats(data))  # avg 272, p95 900
