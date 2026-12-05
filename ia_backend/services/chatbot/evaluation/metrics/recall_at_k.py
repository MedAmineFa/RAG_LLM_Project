"""
Recall@K
========
Question it answers:  "Of all the pieces of information I EXPECTED, what share did I find
in the top K results?"

A question can have several expected targets (several gold_snippets / gold_chunks), for
example an answer spread over two paragraphs. For each question:
    recall = (targets found in the top K) / (total targets)
Recall@K is the average over all questions.

Difference with Hit@K:
    Hit@K    -> at least ONE target found (yes / no)
    Recall@K -> HOW MANY targets found (a fraction)
If every question has exactly one target, Recall@K == Hit@K.

Example (K = 6), 2 questions. Each inner list = rank where each target was found:
    Q1: [2, 5]      -> both found           -> 2/2 = 1.0
    Q2: [3, None]   -> one of two found     -> 1/2 = 0.5
    Recall@6 = (1.0 + 0.5) / 2 = 0.75

Location: services/chatbot/evaluation/metrics/recall_at_k.py
"""
from __future__ import annotations

from typing import Optional


def recall_at_k(target_ranks_per_question: list[list[Optional[int]]], k: int) -> float:
    """
    target_ranks_per_question: for each question, a list with one entry per expected
    target = 1-based rank where it was found, or None if it was not retrieved.
    """
    recalls = []
    for target_ranks in target_ranks_per_question:
        if not target_ranks:  # question without targets: nothing to measure
            continue
        found = sum(1 for rank in target_ranks if rank is not None and rank <= k)
        recalls.append(found / len(target_ranks))
    return sum(recalls) / len(recalls) if recalls else 0.0


if __name__ == "__main__":
    data = [[2, 5], [3, None]]
    print(f"target ranks = {data}")
    print(f"Recall@6 = {recall_at_k(data, 6):.2f}   (expected 0.75)")
    print(f"Recall@3 = {recall_at_k(data, 3):.2f}   (expected 0.50)")
