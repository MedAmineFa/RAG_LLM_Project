from __future__ import annotations

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from services.chatbot.vectorstore import CONNECTION_STRING, get_vectorstore

logger = logging.getLogger(__name__)

COLLECTION_NAME: str = os.getenv("DOCUMENTS_COLLECTION_NAME", "documents_collection")

FTS_CONFIG: str = os.getenv("HYBRID_FTS_CONFIG", "simple")
if not re.fullmatch(r"[a-z_]+", FTS_CONFIG): 
    raise ValueError(f"Invalid HYBRID_FTS_CONFIG: {FTS_CONFIG!r}")

FETCH_K: int = int(os.getenv("HYBRID_FETCH_K", "20"))         
RRF_K: int = int(os.getenv("HYBRID_RRF_K", "60"))            
VECTOR_WEIGHT: float = float(os.getenv("HYBRID_VECTOR_WEIGHT", "1.0"))
KEYWORD_WEIGHT: float = float(os.getenv("HYBRID_KEYWORD_WEIGHT", "1.0"))


_STOPWORDS = {
    # English
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are",
    "was", "were", "be", "what", "which", "who", "how", "why", "when", "where", "do",
    "does", "did", "me", "my", "you", "your", "it", "its", "this", "that", "these",
    "those", "can", "could", "please", "about", "tell", "explain", "from", "by", "at",
    # French
    "le", "la", "les", "un", "une", "des", "du", "de", "d", "l", "et", "ou", "en", "dans",
    "sur", "pour", "avec", "est", "sont", "quoi", "quel", "quelle", "quels", "quelles",
    "qui", "que", "qu", "comment", "pourquoi", "quand", "où", "ce", "cet", "cette",
    "ces", "je", "tu", "il", "elle", "nous", "vous", "mon", "ma", "mes", "ton", "ta",
    "tes", "au", "aux", "par", "cest", "c", "s", "n", "j", "m", "t", "y", "peux", "peut",
    "expliquer", "explique", "dis", "moi",
}


# ── Data model ─────────────────────────────────────────────────────────────────
@dataclass
class Candidate:
    content: str
    vector_rank: Optional[int] = None   
    keyword_rank: Optional[int] = None  
    rrf_score: float = 0.0
    rerank_score: Optional[float] = None


# ── Helpers ────────────────────────────────────────────────────────────────────
@lru_cache(maxsize=1)
def _get_engine() -> Engine:
    return create_engine(CONNECTION_STRING, pool_pre_ping=True, pool_size=5, max_overflow=5)


def _clean(content: str) -> str:
    return re.sub(r"^\s*search_document:\s*", "", content).strip()


def _key(content: str) -> str:
    return " ".join(content.split()).lower()


def build_tsquery(query: str) -> str:
    tokens = re.findall(r"\w+", query.lower(), flags=re.UNICODE)
    seen: list[str] = []
    for tok in tokens:
        if len(tok) < 2 and not tok.isdigit():
            continue
        if tok in _STOPWORDS or tok in seen:
            continue
        seen.append(tok)
    return " | ".join(seen)


# ── Retrievers ─────────────────────────────────────────────────────────────────
def _vector_search(query: str, k: int) -> list[str]:
    db = get_vectorstore(COLLECTION_NAME)
    results = db.similarity_search_with_score(f"search_query: {query}", k=k)
    return [_clean(doc.page_content) for doc, _distance in results]


def _keyword_search(query: str, k: int) -> list[str]:
    tsquery = build_tsquery(query)
    if not tsquery:
        return []

    sql = text(
        f"""
        SELECT e.document,
               ts_rank_cd(to_tsvector('{FTS_CONFIG}', e.document), q) AS rank
        FROM langchain_pg_embedding AS e
        JOIN langchain_pg_collection AS c ON c.uuid = e.collection_id
        CROSS JOIN to_tsquery('{FTS_CONFIG}', :tsquery) AS q
        WHERE c.name = :collection
          AND to_tsvector('{FTS_CONFIG}', e.document) @@ q
        ORDER BY rank DESC
        LIMIT :k
        """
    )
    with _get_engine().connect() as conn:
        rows = conn.execute(
            sql, {"tsquery": tsquery, "collection": COLLECTION_NAME, "k": k}
        ).fetchall()
    return [_clean(row[0]) for row in rows if row[0]]


def _safe(name: str, fn, *args) -> list[str]:
    try:
        return fn(*args)
    except Exception:
        logger.exception("[HybridSearch] %s search failed.", name)
        return []


# ── Fusion ─────────────────────────────────────────────────────────────────────
def reciprocal_rank_fusion(
    vector_hits: list[str],
    keyword_hits: list[str],
    rrf_k: int = RRF_K,
    vector_weight: float = VECTOR_WEIGHT,
    keyword_weight: float = KEYWORD_WEIGHT,
) -> list[Candidate]:
    pool: dict[str, Candidate] = {}

    for rank, content in enumerate(vector_hits, start=1):
        cand = pool.setdefault(_key(content), Candidate(content=content))
        cand.vector_rank = rank
        cand.rrf_score += vector_weight / (rrf_k + rank)

    for rank, content in enumerate(keyword_hits, start=1):
        cand = pool.setdefault(_key(content), Candidate(content=content))
        cand.keyword_rank = rank
        cand.rrf_score += keyword_weight / (rrf_k + rank)

    return sorted(pool.values(), key=lambda c: c.rrf_score, reverse=True)


# ── Public API ─────────────────────────────────────────────────────────────────
def hybrid_search(query: str, k: int = 20) -> list[Candidate]:
    if not query or not query.strip():
        return []
    query = query.strip()

    with ThreadPoolExecutor(max_workers=2) as pool:
        vec_future = pool.submit(_safe, "vector", _vector_search, query, FETCH_K)
        kw_future = pool.submit(_safe, "keyword", _keyword_search, query, FETCH_K)
        vector_hits, keyword_hits = vec_future.result(), kw_future.result()

    fused = reciprocal_rank_fusion(vector_hits, keyword_hits)
    logger.info(
        "[HybridSearch] vector=%d keyword=%d fused=%d (returning %d)",
        len(vector_hits), len(keyword_hits), len(fused), min(k, len(fused)),
    )
    return fused[:k]


def ensure_fts_index() -> None:
    with _get_engine().begin() as conn:
        conn.execute(
            text(
                f"""
                CREATE INDEX IF NOT EXISTS idx_langchain_pg_embedding_fts
                ON langchain_pg_embedding
                USING GIN (to_tsvector('{FTS_CONFIG}', document))
                """
            )
        )
    logger.info("[HybridSearch] GIN full-text index ensured (config=%s).", FTS_CONFIG)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ensure_fts_index()
