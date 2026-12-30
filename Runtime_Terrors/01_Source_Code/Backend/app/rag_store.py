"""
Lightweight in-memory TF-IDF cosine-similarity RAG store backed by `rag_cases`.

Zero external vector DB or paid embedding API required (<5 MB RAM for 800+ cases).
"""
from __future__ import annotations

import logging
import math
import re
import threading
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9\u0900-\u097F]+")
_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
    "has", "have", "had", "not", "been", "but", "near", "our", "your", "their",
    "there", "here", "into", "about", "after", "before", "over", "under", "very",
    "please", "issue", "problem", "reported", "area", "ward", "days", "day",
    "in", "my", "of", "me", "to", "is", "it", "on", "at", "by", "an", "or",
    "as", "be", "no", "so", "up", "if", "do", "we", "he", "she", "they", "them",
    "you", "can", "will", "just", "more", "too", "much", "many", "some", "any",
    "all", "give", "want", "need", "get", "make", "also", "even", "still", "since",
    "only", "like",
}

_lock = threading.RLock()
_cases: List[Dict[str, Any]] = []
_case_index_by_id: Dict[str, int] = {}
_idf: Dict[str, float] = {}
_doc_vectors: List[Dict[str, float]] = []
_doc_norms: List[float] = []


def _stem_token(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 5 and tok.endswith("ing"):
        return tok[:-3]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def _tokenize(text: str) -> List[str]:
    if not text:
        return []
    tokens = _TOKEN_RE.findall(text.lower())
    out: List[str] = []
    for t in tokens:
        if len(t) < 2 or t in _STOPWORDS:
            continue
        stemmed = _stem_token(t)
        if len(stemmed) >= 2 and stemmed not in _STOPWORDS:
            out.append(stemmed)
    return out


def _normalize_case(case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    gid = str(case.get("grievance_id") or "").strip()
    complaint = str(case.get("complaint_text") or "").strip()
    if not gid or not complaint:
        return None
    resolution = str(case.get("resolution_text") or "").strip()
    if not resolution:
        resolution = "Standard departmental SOP applied."
    try:
        res_days = float(case.get("resolution_days", 3.0))
    except (TypeError, ValueError):
        res_days = 3.0
    return {
        "grievance_id": gid,
        "category_id": str(case.get("category_id") or "").strip(),
        "taluka": str(case.get("taluka") or "Nanded").strip(),
        "complaint_text": complaint,
        "resolution_text": resolution,
        "resolution_days": round(max(res_days, 0.5), 1),
    }


def _rebuild_index_locked() -> None:
    global _idf, _doc_vectors, _doc_norms, _case_index_by_id
    n_docs = len(_cases)
    _case_index_by_id = {c["grievance_id"]: i for i, c in enumerate(_cases)}
    if n_docs == 0:
        _idf = {}
        _doc_vectors = []
        _doc_norms = []
        return

    doc_tokens: List[List[str]] = []
    df: Counter[str] = Counter()
    for c in _cases:
        combined = c["complaint_text"]
        toks = _tokenize(combined)
        doc_tokens.append(toks)
        for tok in set(toks):
            df[tok] += 1

    _idf = {tok: math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0 for tok, freq in df.items()}
    _doc_vectors = []
    _doc_norms = []
    for toks in doc_tokens:
        counts = Counter(toks)
        total = max(len(toks), 1)
        vec: Dict[str, float] = {}
        sq_sum = 0.0
        for tok, cnt in counts.items():
            w = (cnt / total) * _idf.get(tok, 1.0)
            vec[tok] = w
            sq_sum += w * w
        _doc_vectors.append(vec)
        _doc_norms.append(math.sqrt(sq_sum) if sq_sum > 0 else 0.0)


def init_rag_store(seed_cases: List[Dict[str, Any]] | None = None) -> int:
    """Reset in-memory TF-IDF index and rebuild IDF + document vectors."""
    with _lock:
        _cases.clear()
        seen: set[str] = set()
        for raw in seed_cases or []:
            norm = _normalize_case(raw)
            if norm and norm["grievance_id"] not in seen:
                _cases.append(norm)
                seen.add(norm["grievance_id"])
        _rebuild_index_locked()
        return len(_cases)


def add_case_to_store(case: Dict[str, Any]) -> None:
    """Replace/insert a resolved case in memory and rebuild index."""
    norm = _normalize_case(case)
    if not norm:
        return
    with _lock:
        idx = _case_index_by_id.get(norm["grievance_id"])
        if idx is not None:
            _cases[idx] = norm
        else:
            _cases.append(norm)
        _rebuild_index_locked()


def persist_and_index_rag_case(db, case: Dict[str, Any]) -> bool:
    """Upsert into `rag_cases` and call add_case_to_store(case)."""
    from app.database import RagCase

    norm = _normalize_case(case)
    if not norm:
        return False
    try:
        existing = db.query(RagCase).filter(RagCase.grievance_id == norm["grievance_id"]).first()
        if existing:
            existing.category_id = norm["category_id"]
            existing.taluka = norm["taluka"]
            existing.complaint_text = norm["complaint_text"]
            existing.resolution_text = norm["resolution_text"]
            existing.resolution_days = norm["resolution_days"]
        else:
            db.add(
                RagCase(
                    grievance_id=norm["grievance_id"],
                    category_id=norm["category_id"],
                    taluka=norm["taluka"],
                    complaint_text=norm["complaint_text"],
                    resolution_text=norm["resolution_text"],
                    resolution_days=norm["resolution_days"],
                )
            )
        db.commit()
        add_case_to_store(norm)
        return True
    except Exception as exc:
        db.rollback()
        logger.exception("Failed to persist RAG case %s: %s", norm["grievance_id"], exc)
        return False


def retrieve_similar_cases(
    query_text: str,
    top_k: int = 3,
    category_id: Optional[str] = None,
    related_category_ids: Optional[Sequence[str]] = None,
    taluka: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Return top-k cosine-similar precedents scoped to the target (and genuinely related) categories.

    When `category_id` is provided, unrelated categories (e.g., Welfare vs Roads) are strictly excluded.
    Same-taluka precedents receive a bounded ranking boost.
    """
    toks = _tokenize(query_text or "")
    if not toks:
        return []

    target_cat = (category_id or "").strip().upper()
    related_cats = {
        str(c).strip().upper()
        for c in (related_category_ids or [])
        if str(c).strip()
    } - ({target_cat} if target_cat else set())
    target_taluka = (taluka or "").strip().lower()

    with _lock:
        if not _cases:
            return []
        q_counts = Counter(toks)
        total = max(len(toks), 1)
        q_vec: Dict[str, float] = {}
        q_sq = 0.0
        for tok, cnt in q_counts.items():
            idf_val = _idf.get(tok)
            if idf_val is None:
                continue
            w = (cnt / total) * idf_val
            q_vec[tok] = w
            q_sq += w * w
        if q_sq <= 0.0:
            return []
        q_norm = math.sqrt(q_sq)

        primary_scored: List[tuple[float, float, int]] = []
        related_scored: List[tuple[float, float, int]] = []
        unfiltered_scored: List[tuple[float, float, int]] = []

        for idx, (d_vec, d_norm) in enumerate(zip(_doc_vectors, _doc_norms)):
            if d_norm <= 0.0:
                continue
            case_cat = str(_cases[idx].get("category_id") or "").strip().upper()
            if target_cat and case_cat != target_cat and case_cat not in related_cats:
                continue

            if len(q_vec) <= len(d_vec):
                dot = sum(w * d_vec.get(tok, 0.0) for tok, w in q_vec.items())
            else:
                dot = sum(w * q_vec.get(tok, 0.0) for tok, w in d_vec.items())
            sim = dot / (q_norm * d_norm)
            if sim <= 0.05:
                continue

            taluka_boost = 0.25 if (target_taluka and str(_cases[idx].get("taluka") or "").strip().lower() == target_taluka) else 0.0
            rank_score = min(sim + taluka_boost, 0.99)
            entry = (rank_score, sim, idx)
            if not target_cat:
                unfiltered_scored.append(entry)
            elif case_cat == target_cat:
                primary_scored.append(entry)
            else:
                related_scored.append(entry)

        limit = max(1, top_k)
        if target_cat:
            primary_scored.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
            chosen = primary_scored[:limit]
            if len(chosen) < limit and related_scored:
                related_scored.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
                chosen.extend(related_scored[: limit - len(chosen)])
        else:
            unfiltered_scored.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
            chosen = unfiltered_scored[:limit]

        results: List[Dict[str, Any]] = []
        for _rank, sim, idx in chosen:
            c = _cases[idx]
            results.append(
                {
                    "grievance_id": c["grievance_id"],
                    "category_id": c["category_id"],
                    "taluka": c["taluka"],
                    "complaint_text": c["complaint_text"],
                    "resolution_text": c["resolution_text"],
                    "resolution_days": c["resolution_days"],
                    "similarity_score": round(min(sim, 0.99), 2),
                }
            )
        return results


def index_historical_grievances(source=None) -> int:
    """Load precedents from `rag_cases` (or explicit list / SQLAlchemy session) into memory."""
    if isinstance(source, list):
        count = init_rag_store(source)
        logger.info("Indexed %d RAG cases from explicit list.", count)
        return count

    from app.database import RagCase, SessionLocal

    own_session = source is None
    db = SessionLocal() if own_session else source
    try:
        rows = db.query(RagCase).all()
        seed = [
            {
                "grievance_id": r.grievance_id,
                "category_id": r.category_id,
                "taluka": r.taluka,
                "complaint_text": r.complaint_text,
                "resolution_text": r.resolution_text,
                "resolution_days": r.resolution_days,
            }
            for r in rows
        ]
        count = init_rag_store(seed)
        logger.info("Indexed %d RAG cases from database.", count)
        return count
    finally:
        if own_session:
            db.close()
