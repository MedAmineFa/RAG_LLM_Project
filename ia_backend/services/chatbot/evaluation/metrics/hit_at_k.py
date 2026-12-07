from __future__ import annotations

from typing import Optional


def hit_at_k(first_ranks: list[Optional[int]], k: int) -> float:
    if not first_ranks:
        return 0.0
    hits = sum(1 for rank in first_ranks if rank is not None and rank <= k)
    return hits / len(first_ranks)


if __name__ == "__main__":
    ranks = [1, 4, 9, None]
    print(f"first ranks = {ranks}")
    print(f"Hit@1 = {hit_at_k(ranks, 1):.2f}   (expected 0.25)")
    print(f"Hit@6 = {hit_at_k(ranks, 6):.2f}   (expected 0.50)")
