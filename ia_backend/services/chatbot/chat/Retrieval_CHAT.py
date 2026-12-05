import logging
import os

from dotenv import load_dotenv

from services.chatbot.chat.hybrid_search import hybrid_search
from services.chatbot.chat.reranker import rerank

load_dotenv()

logger = logging.getLogger(__name__)


RERANK_CANDIDATES: int = int(os.getenv("RERANK_CANDIDATES", "20"))


def retrieve_documents(query: str, top_k: int = 6) -> list[dict]:
    try:
        candidates = hybrid_search(query, k=max(RERANK_CANDIDATES, top_k))
        top = rerank(query, candidates, top_n=top_k)
        return [
            {
                "content": c.content,
                "score": c.rerank_score if c.rerank_score is not None else c.rrf_score,
                "vector_rank": c.vector_rank,
                "keyword_rank": c.keyword_rank,
            }
            for c in top
        ]
    except Exception as e:
        logger.error("Error retrieving documents for query '%s': %s", query, e)
        return []
