from __future__ import annotations

import argparse
import json
import logging
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from services.chatbot.chat import reranker as reranker_module  # noqa: E402
from services.chatbot.evaluation.metrics import hit_at_k, latency_stats, mrr, recall_at_k  # noqa: E402
from services.chatbot.chat.hybrid_search import (  # noqa: E402
    COLLECTION_NAME,
    _clean,
    _get_engine,
    _keyword_search,
    _vector_search,
    hybrid_search,
)
from services.chatbot.chat.reranker import rerank  # noqa: E402

logger = logging.getLogger("eval_retrieval")

ALL_MODES = ("vector", "keyword", "hybrid", "hybrid_rerank")
CUTOFFS = (1, 3, 6)
DEFAULT_CANDIDATES = int(os.getenv("RERANK_CANDIDATES", "20"))


# ══════════════════════════════════════════════════════════════════════════════
# Text normalisation + relevance matching
# ══════════════════════════════════════════════════════════════════════════════
def normalize(text: str) -> str:
    """NFKC + strip accents + lowercase + collapse whitespace (PDF text is messy)."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in unicodedata.normalize("NFD", text) if not unicodedata.combining(ch))
    return " ".join(text.casefold().split())


@dataclass
class Target:
    kind: str   
    value: str

    def matches(self, chunk_norm: str) -> bool:
        if self.kind == "snippet":
            return self.value in chunk_norm
        return self.value == chunk_norm


def build_targets(item: dict) -> list[Target]:
    targets = [Target("snippet", normalize(s)) for s in item.get("gold_snippets", []) if s.strip()]
    targets += [Target("chunk", normalize(c)) for c in item.get("gold_chunks", []) if c.strip()]
    return targets


@dataclass
class QuestionResult:
    first_rank: int | None            
    target_ranks: list[int | None]   
    latency_ms: float
    retrieved_preview: list[str] = field(default_factory=list)
    error: str | None = None


def score_retrieval(retrieved: list[str], targets: list[Target]) -> tuple[int | None, list[int | None]]:
    chunks_norm = [normalize(c) for c in retrieved]
    target_ranks: list[int | None] = []
    for target in targets:
        rank = next((i for i, c in enumerate(chunks_norm, start=1) if target.matches(c)), None)
        target_ranks.append(rank)
    found = [r for r in target_ranks if r is not None]
    return (min(found) if found else None), target_ranks


# ══════════════════════════════════════════════════════════════════════════════
# Retrieval strategies
# ══════════════════════════════════════════════════════════════════════════════
def run_mode(mode: str, query: str, k: int, candidates: int) -> list[str]:
    if mode == "vector":
        return _vector_search(query, k)
    if mode == "keyword":
        return _keyword_search(query, k)

    fused = hybrid_search(query, k=max(candidates, k))
    if mode == "hybrid":
        return [c.content for c in fused[:k]]
    if mode == "hybrid_rerank":
        return [c.content for c in rerank(query, fused, top_n=k)]
    raise ValueError(f"Unknown mode: {mode}")


# ══════════════════════════════════════════════════════════════════════════════
# Metrics
# ══════════════════════════════════════════════════════════════════════════════
def aggregate(results: list[QuestionResult], cutoffs: tuple[int, ...]) -> dict:
    """Turn per-question results into the final numbers. Each metric lives in its own file:
    services/chatbot/evaluation/metrics/{hit_at_k,recall_at_k,mrr,latency}.py"""
    first_ranks = [r.first_rank for r in results]
    target_ranks = [r.target_ranks for r in results]

    metrics: dict = {}
    for k in cutoffs:
        metrics[f"hit@{k}"] = hit_at_k(first_ranks, k)
        metrics[f"recall@{k}"] = recall_at_k(target_ranks, k)
    metrics["mrr"] = mrr(first_ranks, max_k=max(cutoffs))
    metrics.update(latency_stats([r.latency_ms for r in results]))
    metrics["errors"] = sum(1 for r in results if r.error)
    return metrics


def print_table(all_metrics: dict[str, dict], cutoffs: tuple[int, ...]) -> None:
    cols = [f"hit@{k}" for k in cutoffs] + [f"recall@{k}" for k in cutoffs] + ["mrr"]
    header = f"{'strategy':<15}" + "".join(f"{c:>10}" for c in cols) + f"{'avg ms':>10}{'p95 ms':>10}"
    print("\n" + header)
    print("-" * len(header))
    for mode, m in all_metrics.items():
        row = f"{mode:<15}" + "".join(f"{m[c]:>10.3f}" for c in cols)
        row += f"{m['latency_avg_ms']:>10.0f}{m['latency_p95_ms']:>10.0f}"
        print(row)
    print()


def print_comparisons(per_mode: dict[str, list[QuestionResult]], items: list[dict], k: int) -> None:
    """Which questions did each upgrade rescue or break? (at cutoff k)"""

    def hit(mode: str, i: int) -> bool:
        r = per_mode[mode][i]
        return r.first_rank is not None and r.first_rank <= k

    def compare(better: str, base: str) -> None:
        if better not in per_mode or base not in per_mode:
            return
        rescued = [items[i]["id"] for i in range(len(items)) if hit(better, i) and not hit(base, i)]
        broken = [items[i]["id"] for i in range(len(items)) if hit(base, i) and not hit(better, i)]
        print(f"{better} vs {base} @top-{k}:  rescued {len(rescued)}  |  broken {len(broken)}")
        if rescued:
            print(f"   rescued: {', '.join(map(str, rescued[:15]))}{' ...' if len(rescued) > 15 else ''}")
        if broken:
            print(f"   broken : {', '.join(map(str, broken[:15]))}{' ...' if len(broken) > 15 else ''}")

    print("Per-question comparison")
    compare("hybrid", "vector")
    compare("hybrid_rerank", "hybrid")
    compare("hybrid_rerank", "vector")
    print()


# ══════════════════════════════════════════════════════════════════════════════
# Evaluation loop
# ══════════════════════════════════════════════════════════════════════════════
def load_questions(path: Path) -> list[dict]:
    items = json.loads(path.read_text(encoding="utf-8"))
    valid = []
    for i, item in enumerate(items, start=1):
        item.setdefault("id", f"q{i}")
        if not item.get("question", "").strip():
            logger.warning("Skipping %s: empty question.", item["id"])
            continue
        if not build_targets(item):
            logger.warning("Skipping %s: no gold_snippets / gold_chunks.", item["id"])
            continue
        valid.append(item)
    return valid


def evaluate(items: list[dict], modes: list[str], k: int, candidates: int) -> dict[str, list[QuestionResult]]:
    if "hybrid_rerank" in modes:
        reranker_module.warmup()
        if not reranker_module.RERANK_ENABLED or reranker_module._get_model() is None:
            print("WARNING: reranker unavailable (disabled or model failed to load). "
                  "Dropping 'hybrid_rerank' from the comparison.")
            modes = [m for m in modes if m != "hybrid_rerank"]

    # Warm-up pass (not recorded): opens DB connections, loads the embedding model in Ollama...
    for mode in modes:
        try:
            run_mode(mode, items[0]["question"], k, candidates)
        except Exception:
            pass

    per_mode: dict[str, list[QuestionResult]] = {m: [] for m in modes}
    for idx, item in enumerate(items, start=1):
        targets = build_targets(item)
        for mode in modes:
            t0 = time.perf_counter()
            try:
                retrieved = run_mode(mode, item["question"], k, candidates)
                error = None
            except Exception as e:  # keep evaluating even if one query fails
                retrieved, error = [], str(e)
            latency = (time.perf_counter() - t0) * 1000
            first_rank, target_ranks = score_retrieval(retrieved, targets)
            per_mode[mode].append(
                QuestionResult(
                    first_rank=first_rank,
                    target_ranks=target_ranks,
                    latency_ms=latency,
                    retrieved_preview=[c[:90].replace("\n", " ") for c in retrieved],
                    error=error,
                )
            )
        print(f"\r  evaluated {idx}/{len(items)} questions", end="", flush=True)
    print()
    return per_mode


def print_misses(per_mode: dict[str, list[QuestionResult]], items: list[dict], mode: str, k: int, limit: int = 10) -> None:
    """Show questions the final pipeline still misses: these drive your next improvement."""
    if mode not in per_mode:
        return
    misses = [i for i, r in enumerate(per_mode[mode]) if r.first_rank is None or r.first_rank > k]
    print(f"Questions still missed by '{mode}' @top-{k}: {len(misses)}/{len(items)}")
    for i in misses[:limit]:
        print(f"  [{items[i]['id']}] {items[i]['question']}")
    print()


# ══════════════════════════════════════════════════════════════════════════════
# Synthetic test-set generation (bootstrap only: REVIEW the output)
# ══════════════════════════════════════════════════════════════════════════════
_GEN_PROMPT = """You create evaluation questions for a document retrieval system.

Given a PASSAGE from a finance document, write ONE question that a real user of a financial \
web application might ask and that this passage answers.

Rules:
- Write the question in the SAME LANGUAGE as the passage.
- The question must be natural and self-contained (understandable without seeing the passage).
- Do NOT copy long exact phrases from the passage; paraphrase when possible.
- Never mention "the passage", "the text" or "the document".
- Reply with ONLY a JSON object: {{"question": "..."}}

PASSAGE:
{passage}
"""


def _extract_json(raw: str) -> dict | None:
    raw = re.sub(r"```(?:json)?", "", raw).strip()
    match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def generate_dataset(n: int, out_path: Path, min_chars: int = 300) -> None:
    import requests
    from sqlalchemy import text

    api_key = os.getenv("API_KEY")
    if not api_key:
        raise SystemExit("API_KEY (Groq) not found in environment / .env")
    model = os.getenv("EVAL_LLM_MODEL", "openai/gpt-oss-120b")
    url = "https://api.groq.com/openai/v1/chat/completions"

    sql = text(
        """
        SELECT e.document
        FROM langchain_pg_embedding AS e
        JOIN langchain_pg_collection AS c ON c.uuid = e.collection_id
        WHERE c.name = :collection AND length(e.document) > :min_chars
        ORDER BY random()
        LIMIT :n
        """
    )
    with _get_engine().connect() as conn:
        rows = conn.execute(sql, {"collection": COLLECTION_NAME, "min_chars": min_chars, "n": n}).fetchall()
    passages = [_clean(r[0]) for r in rows if r[0]]
    if not passages:
        raise SystemExit(f"No chunks found in collection '{COLLECTION_NAME}'. Did you run the indexer?")

    items: list[dict] = []
    for i, passage in enumerate(passages, start=1):
        try:
            resp = requests.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": _GEN_PROMPT.format(passage=passage)}],
                    "temperature": 0.4,
                    "max_tokens": 1000,  # reasoning models spend tokens thinking before answering
                },
                timeout=60,
            )
            resp.raise_for_status()
            parsed = _extract_json(resp.json()["choices"][0]["message"]["content"] or "")
            question = (parsed or {}).get("question", "").strip()
            if not question:
                raise ValueError("empty / unparsable LLM output")
            items.append({"id": f"gen{i}", "question": question, "gold_snippets": [], "gold_chunks": [passage]})
            print(f"  [{i}/{len(passages)}] {question}")
        except Exception as e:
            print(f"  [{i}/{len(passages)}] skipped ({e})")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"\nSaved {len(items)} questions to {out_path}\n"
        "IMPORTANT: review them. LLM-written questions tend to reuse the passage's own words,\n"
        "which favours keyword/hybrid search. Rewrite a few as real users would (typos, abbreviations,\n"
        "paraphrases, mixed French/English) for a fairer test. Each question has exactly one gold chunk,\n"
        "so a neighbouring overlapping chunk that also answers it is counted as a miss."
    )


# ══════════════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════════════
def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate retrieval strategies (vector / keyword / hybrid / rerank).")
    parser.add_argument("--questions", type=Path, help="Path to the JSON test set.")
    parser.add_argument("--generate", type=int, metavar="N", help="Bootstrap a test set of N questions from your indexed chunks.")
    parser.add_argument("--out", type=Path, default=Path("eval_questions.json"), help="Output file for --generate.")
    parser.add_argument("--k", type=int, default=6, help="Final top-k passed to the LLM (default 6).")
    parser.add_argument("--candidates", type=int, default=DEFAULT_CANDIDATES, help="Fused candidates given to the reranker.")
    parser.add_argument("--modes", nargs="+", choices=ALL_MODES, default=list(ALL_MODES))
    parser.add_argument("--report", type=Path, help="Optional path to save a detailed JSON report.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)

    if args.generate:
        generate_dataset(args.generate, args.out)
        return
    if not args.questions:
        parser.error("Provide --questions FILE (or --generate N to create one).")

    items = load_questions(args.questions)
    if not items:
        raise SystemExit("No valid questions in the test set.")
    cutoffs = tuple(sorted({c for c in CUTOFFS if c <= args.k} | {args.k}))

    print(f"Evaluating {len(items)} questions | modes={args.modes} | k={args.k} | candidates={args.candidates}")
    per_mode = evaluate(items, list(args.modes), args.k, args.candidates)

    all_metrics = {mode: aggregate(results, cutoffs) for mode, results in per_mode.items()}
    print_table(all_metrics, cutoffs)
    print_comparisons(per_mode, items, args.k)
    print_misses(per_mode, items, "hybrid_rerank" if "hybrid_rerank" in per_mode else list(per_mode)[-1], args.k)

    if args.report:
        report = {
            "settings": {"k": args.k, "candidates": args.candidates, "n_questions": len(items)},
            "metrics": all_metrics,
            "questions": [
                {
                    "id": item["id"],
                    "question": item["question"],
                    "results": {
                        mode: {
                            "first_rank": per_mode[mode][i].first_rank,
                            "latency_ms": round(per_mode[mode][i].latency_ms, 1),
                            "top_chunks": per_mode[mode][i].retrieved_preview,
                            "error": per_mode[mode][i].error,
                        }
                        for mode in per_mode
                    },
                }
                for i, item in enumerate(items)
            ],
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Detailed report saved to {args.report}")


if __name__ == "__main__":
    main()
