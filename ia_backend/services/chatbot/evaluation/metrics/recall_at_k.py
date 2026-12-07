from __future__ import annotations

from typing import Optional


def recall_at_k(target_ranks_per_question: list[list[Optional[int]]], k: int) -> float:
    recalls = []
    for target_ranks in target_ranks_per_question:
        if not target_ranks: 
            continue
        found = sum(1 for rank in target_ranks if rank is not None and rank <= k)
        recalls.append(found / len(target_ranks))
    return sum(recalls) / len(recalls) if recalls else 0.0


if __name__ == "__main__":
    data = [[2, 5], [3, None]]
    print(f"target ranks = {data}")
    print(f"Recall@6 = {recall_at_k(data, 6):.2f}   (expected 0.75)")
    print(f"Recall@3 = {recall_at_k(data, 3):.2f}   (expected 0.50)")
