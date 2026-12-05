from __future__ import annotations

import logging
import os
import threading
from typing import Optional

from services.chatbot.chat.hybrid_search import Candidate

logger = logging.getLogger(__name__)

RERANK_ENABLED: bool = os.getenv("RERANK_ENABLED", "true").lower() in {"1", "true", "yes"}
RERANK_MODEL: str = os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
RERANK_MAX_LENGTH: int = int(os.getenv("RERANK_MAX_LENGTH", "512"))
RERANK_BATCH_SIZE: int = int(os.getenv("RERANK_BATCH_SIZE", "16"))

_model = None
_load_failed = False
_lock = threading.Lock()


def _get_model():
    """Lazy, thread-safe, load-once. Returns None if the model is unavailable."""
    global _model, _load_failed
    if _model is not None or _load_failed:
        return _model
    with _lock:
        if _model is None and not _load_failed:
            try:
                from sentence_transformers import CrossEncoder 

                logger.info("[Reranker] Loading '%s'...", RERANK_MODEL)
                _model = CrossEncoder(RERANK_MODEL, max_length=RERANK_MAX_LENGTH)
                logger.info("[Reranker] Model ready.")
            except Exception:
                logger.exception("[Reranker] Could not load model, reranking disabled.")
                _load_failed = True
    return _model


def warmup() -> None:
    if RERANK_ENABLED:
        _get_model()


def rerank(query: str, candidates: list[Candidate], top_n: int) -> list[Candidate]:
    if not candidates:
        return []
    if not RERANK_ENABLED:
        return candidates[:top_n]

    model = _get_model()
    if model is None:
        return candidates[:top_n]

    try:
        pairs = [(query, c.content) for c in candidates]
        scores = model.predict(pairs, batch_size=RERANK_BATCH_SIZE, show_progress_bar=False)
        for cand, score in zip(candidates, scores):
            cand.rerank_score = float(score)
        ranked = sorted(candidates, key=lambda c: c.rerank_score or 0.0, reverse=True)
        logger.info(
            "[Reranker] %d candidates -> top %d (best score=%.3f)",
            len(candidates), top_n, ranked[0].rerank_score or 0.0,
        )
        return ranked[:top_n]
    except Exception:
        logger.exception("[Reranker] Scoring failed, keeping hybrid order.")
        return candidates[:top_n]
