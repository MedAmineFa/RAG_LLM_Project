"""
Hit@K
=====
Question it answers:  "Did I find the right information AT ALL in the top K results?"

For each question we look at the rank of the FIRST relevant chunk:
    rank <= K  -> hit   (1)
    rank > K or never found -> miss (0)
Hit@K is the average over all questions.

Why K = 6 matters: your chatbot sends exactly 6 chunks to the LLM.
If the right chunk is not in those 6, the LLM cannot answer correctly.

Example (K = 6), 4 questions, rank of first relevant chunk:
    [1, 4, 9, None]  ->  hits = 2 (ranks 1 and 4)  ->  Hit@6 = 2/4 = 0.50

Location: services/chatbot/evaluation/metrics/hit_at_k.py
"""
from __future__ import annotations

from typing import Optional


def hit_at_k(first_ranks: list[Optional[int]], k: int) -> float:
    """
    first_ranks: one entry per question = 1-based rank of the first relevant chunk,
                 or None if no relevant chunk was retrieved.
    """
    if not first_ranks:
        return 0.0
    hits = sum(1 for rank in first_ranks if rank is not None and rank <= k)
    return hits / len(first_ranks)


if __name__ == "__main__":
    ranks = [1, 4, 9, None]
    print(f"first ranks = {ranks}")
    print(f"Hit@1 = {hit_at_k(ranks, 1):.2f}   (expected 0.25)")
    print(f"Hit@6 = {hit_at_k(ranks, 6):.2f}   (expected 0.50)")
