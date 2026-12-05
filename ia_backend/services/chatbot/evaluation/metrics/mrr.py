"""
MRR (Mean Reciprocal Rank)
==========================
Question it answers:  "How HIGH in the list is the first right answer?"

For each question:  score = 1 / rank_of_first_relevant_chunk
    rank 1 -> 1.00   rank 2 -> 0.50   rank 3 -> 0.33   rank 4 -> 0.25   not found -> 0
MRR is the average over all questions.

Why it matters: two systems can have the same Hit@6 but a very different MRR.
The one that puts the right chunk FIRST has the higher MRR. This is exactly what a
reranker improves: it does not find new chunks, it re-orders the ones already found.

Example, 4 questions, rank of first relevant chunk:
    [1, 2, 4, None]  ->  (1 + 0.5 + 0.25 + 0) / 4 = 0.4375

Location: services/chatbot/evaluation/metrics/mrr.py
"""
from __future__ import annotations

from typing import Optional


def mrr(first_ranks: list[Optional[int]], max_k: Optional[int] = None) -> float:
    """
    first_ranks: one entry per question = 1-based rank of the first relevant chunk,
                 or None if not found.
    max_k:       ignore ranks beyond this cutoff (treated as a miss). None = no cutoff.
    """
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
