from __future__ import annotations

from typing import Optional


def mrr(first_ranks: list[Optional[int]], max_k: Optional[int] = None) -> float:
    if not first_ranks:
        return 0.0
    total = 0.0
    for rank in first_ranks:
        if rank is None or (max_k is not None and rank > max_k):
            continue
        total += 1.0 / rank
    return total / len(first_ranks)


if __name__ == "__main__":
    ranks = [1, 2, 4, None]
    print(f"first ranks = {ranks}")
    print(f"MRR = {mrr(ranks):.4f}   (expected 0.4375)")
