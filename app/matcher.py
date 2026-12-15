"""Topic -> executive matching.

Stage A: embedding similarity (cheap recall filter).
Stage B: a local chat model judges which candidates actually fit and explains why.
Fallbacks: embedding-only ranking, LLM over everyone, or the no-match list of all executives.
"""

import json
import logging
import time
from collections.abc import Callable

from app.config import Settings, get_settings
from app.embeddings import Embedder, cosine, profile_hash
from app.llm import ChatLLM
from app.schemas import NO_MATCH_MESSAGE, Executive, ExecutiveOut, SearchResponse

log = logging.getLogger(__name__)

EMBED_REASON = "Profile closely related to your topic"
# Embedding-only fallback: nomic cosine scores are compressed (~0.3-0.6), so besides the absolute
# threshold keep only executives within this margin of the best score.
EMBED_MARGIN = 0.03

SYSTEM_PROMPT = """You route meeting requests inside a company. A user describes a meeting topic in their \
own words; you score how well each executive in the given list fits as the person to meet about it: \
someone who would own, decide on, or advise on the topic.

How to score:
- Work out what the topic is really about, not its exact words. Paraphrases, synonyms, examples and \
everyday language count (e.g. "malware on laptops" is cybersecurity; "pay rise" is compensation; \
"supplier terms" is vendor contracts).
- Score each executive on their own merits, using their listed areas, their title and their bio, \
including clearly adjacent responsibilities.
- A topic can have two facets owned by different executives; then BOTH score high. Examples: \
"pay for a new data warehouse" = money (finance) + data platform (technology); \
"recruit nurses for the clinic" = hiring (HR) + the clinic's domain owner.
- Only the facets the topic actually names count. Do not invent facets: any initiative could \
"cost money", "need staff" or "use IT", and that alone is NOT a fit (score it 0.2 or lower).
- Gibberish, or topics unrelated to running the company (recipes, sports, movies, personal errands, \
jokes): score every executive 0.

Respond with ONLY this JSON object, with exactly one entry for EVERY executive id given:
{"matches": [{"id": "<executive id>", "relevance": <number 0 to 1>, \
"reason": "<one sentence to the user, using 'you'/'your', on why this executive can help with your topic>"}]}
relevance: 0.9 = owns the topic; 0.7 = clearly owns a named facet of it; 0.2 or less = not a fit.
Use ONLY the ids given. Never invent ids."""


def _to_float(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str):
        s = v.strip().rstrip("%").strip()
        try:
            f = float(s)
        except ValueError:
            return {"high": 0.9, "medium": 0.7, "low": 0.3}.get(s.lower())
        if v.strip().endswith("%"):
            f /= 100
    else:
        return None
    if f > 1 and f <= 100:  # some models answer on a 0-100 or 0-10 scale
        f = f / 10 if f <= 10 else f / 100
    return max(0.0, min(1.0, f))


def parse_matches(data) -> list[tuple[str, float, str]]:
    """Defensively extract (id, relevance, reason) triples from whatever JSON shape the model returned."""
    items = None
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("matches", "executives", "results", "match", "executive"):
            if key in data:
                items = data[key]
                break
        else:
            if "id" in data or "executiveId" in data:
                items = [data]
            else:
                # {"exec-cto": 0.9, ...} or {"exec-cto": {"relevance": ..}}
                items = [
                    {"id": k, **v} if isinstance(v, dict) else {"id": k, "relevance": v}
                    for k, v in data.items()
                ]
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        if isinstance(it, str):
            out.append((it.strip(), 1.0, ""))
            continue
        if not isinstance(it, dict):
            continue
        ident = it.get("id") or it.get("executiveId") or it.get("executive_id") or it.get("executive")
        if not isinstance(ident, str):
            continue
        rel = None
        for key in ("relevance", "score", "confidence"):
            if key in it:
                rel = _to_float(it[key])
                break
        if rel is None:
            rel = 1.0 if not any(k in it for k in ("relevance", "score", "confidence")) else 0.0
        reason = it.get("reason") or it.get("explanation") or it.get("why") or ""
        out.append((ident.strip(), rel, str(reason).strip()))
    return out


class Matcher:
    def __init__(
        self,
        embedder: Embedder | None = None,
        llm: ChatLLM | None = None,
        stored_embeddings: Callable[[], dict[str, tuple[str, list[float]]]] | None = None,
        settings: Settings | None = None,
    ):
        self.settings = settings or get_settings()
        self.embedder = embedder or Embedder(self.settings)
        self.llm = llm or ChatLLM(self.settings)
        self.stored_embeddings = stored_embeddings
        self._cache: dict[tuple[str, str], list[float]] = {}

    # ---- Stage A ---------------------------------------------------------------------------------

    def _vectors(self, executives: list[Executive]) -> dict[str, list[float]]:
        model = self.settings.ollama_embed_model
        hashes = {e.executiveId: profile_hash(e.profile_text(), model) for e in executives}
        missing = [e for e in executives if (e.executiveId, hashes[e.executiveId]) not in self._cache]
        if missing and self.stored_embeddings is not None:
            try:
                stored = self.stored_embeddings() or {}
            except Exception as ex:  # storage trouble must not break search
                log.warning("stored embeddings unavailable: %s", type(ex).__name__)
                stored = {}
            for e in missing:
                h, vec = stored.get(e.executiveId, (None, None))
                if h == hashes[e.executiveId] and vec:
                    self._cache[(e.executiveId, h)] = [float(x) for x in vec]
            missing = [e for e in missing if (e.executiveId, hashes[e.executiveId]) not in self._cache]
        if missing:
            vecs = self.embedder.embed_documents([e.profile_text() for e in missing])
            for e, v in zip(missing, vecs, strict=True):
                self._cache[(e.executiveId, hashes[e.executiveId])] = v
        return {e.executiveId: self._cache[(e.executiveId, hashes[e.executiveId])] for e in executives}

    def _rank(self, topic: str, executives: list[Executive]) -> list[tuple[Executive, float]]:
        q = self.embedder.embed_query(topic)
        vecs = self._vectors(executives)
        scored = [(e, cosine(q, vecs[e.executiveId])) for e in executives]
        scored.sort(key=lambda p: p[1], reverse=True)
        return scored

    # ---- Stage B ---------------------------------------------------------------------------------

    def _llm_judge(self, topic: str, candidates: list[Executive]) -> list[tuple[Executive, float, str]]:
        if not candidates:
            return []
        listing = [
            {"id": e.executiveId, "name": e.name, "title": e.title, "areas": e.topics, "bio": e.bio}
            for e in candidates
        ]
        user = (
            f"Executives:\n{json.dumps(listing, ensure_ascii=False, indent=1)}\n\n"
            f"Meeting topic: {json.dumps(topic, ensure_ascii=False)}\n\n"
            f"Score every one of these ids: {', '.join(e.executiveId for e in candidates)}."
        )
        data = self.llm.json_chat(SYSTEM_PROMPT, user)
        by_id = {e.executiveId: e for e in candidates}
        best: dict[str, tuple[float, str]] = {}
        for ident, rel, reason in parse_matches(data):
            if ident not in by_id:
                if ident:
                    log.info("llm returned id outside candidate set; dropped")
                continue
            if rel < self.settings.llm_relevance_threshold:
                continue
            if ident not in best or rel > best[ident][0]:
                best[ident] = (rel, reason or EMBED_REASON)
        out = [(by_id[i], rel, reason) for i, (rel, reason) in best.items()]
        out.sort(key=lambda t: (-t[1], t[0].name))
        return out

    # ---- Pipeline --------------------------------------------------------------------------------

    def search(self, topic: str, executives: list[Executive]) -> SearchResponse:
        if not executives:
            return SearchResponse(matched=False, message=NO_MATCH_MESSAGE, method="none", executives=[])
        topic = topic.strip()
        s = self.settings
        t0 = time.perf_counter()
        results: list[tuple[Executive, float, str]] = []
        method = "none"

        ranked: list[tuple[Executive, float]] | None
        try:
            ranked = self._rank(topic, executives)
        except Exception as ex:
            log.warning("embedding stage failed: %s", type(ex).__name__)
            ranked = None
        t_embed = time.perf_counter()

        if ranked is not None:
            candidates = [e for e, score in ranked if score >= s.embed_floor][: s.max_candidates]
            try:
                results = self._llm_judge(topic, candidates)
                method = "llm"
            except Exception as ex:
                log.warning("llm stage failed (%s); using embedding ranking", type(ex).__name__)
                results = [
                    (e, round(score, 3), EMBED_REASON)
                    for e, score in ranked[: s.max_candidates]
                    if score >= s.embed_only_threshold and score >= ranked[0][1] - EMBED_MARGIN
                ]
                method = "embedding"
        else:
            try:
                results = self._llm_judge(topic, executives)
                method = "llm-only"
            except Exception as ex:
                log.warning("llm-only stage failed: %s", type(ex).__name__)
                results, method = [], "none"

        t_end = time.perf_counter()
        log.info(
            "match method=%s results=%d candidates_pool=%d embed_ms=%.0f total_ms=%.0f",
            method,
            len(results),
            len(executives),
            (t_embed - t0) * 1000,
            (t_end - t0) * 1000,
        )

        if not results:
            return SearchResponse(
                matched=False,
                message=NO_MATCH_MESSAGE,
                method=method,
                executives=[ExecutiveOut.from_exec(e) for e in sorted(executives, key=lambda e: e.name)],
            )
        return SearchResponse(
            matched=True,
            message=None,
            method=method,
            executives=[ExecutiveOut.from_exec(e, rel, reason) for e, rel, reason in results],
        )
