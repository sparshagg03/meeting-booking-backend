"""Matcher tests with a fake embedder and fake LLM (no network)."""

import pytest

from app.config import Settings
from app.embeddings import DOC_PREFIX, QUERY_PREFIX, cosine, profile_hash
from app.llm import LLMError
from app.matcher import Matcher, parse_matches
from app.schemas import NO_MATCH_MESSAGE, Executive

# 3-dim "semantic" space: [tech, finance, people]
KEYWORDS = {
    "security": (1, 0, 0),
    "phishing": (1, 0, 0),
    "technology": (1, 0, 0),
    "budget": (0, 1, 0),
    "financial": (0, 1, 0),
    "human": (0, 0, 1),
    "burned": (0, 0, 1),
}


def _vec(text: str) -> list[float]:
    v = [0.0, 0.0, 0.0]
    for word, k in KEYWORDS.items():
        if word in text.lower():
            v = [a + b for a, b in zip(v, k, strict=True)]
    return v if any(v) else [0.01, 0.01, 0.01]


class FakeEmbedder:
    def __init__(self, fail=False):
        self.fail = fail
        self.doc_calls = 0

    def embed_documents(self, texts):
        if self.fail:
            raise RuntimeError("embed down")
        self.doc_calls += 1
        return [_vec(t) for t in texts]

    def embed_query(self, text):
        if self.fail:
            raise RuntimeError("embed down")
        return _vec(text)


class FakeLLM:
    def __init__(self, reply=None, fail=False):
        self.reply = reply if reply is not None else {"matches": []}
        self.fail = fail
        self.calls = []

    def json_chat(self, system, user):
        self.calls.append(user)
        if self.fail:
            raise LLMError("llm down")
        return self.reply(user) if callable(self.reply) else self.reply


def _ex(i, name, title, topics, bio=""):
    return Executive(
        executiveId=i, name=name, email=f"{i}@x.example", title=title, topics=topics, bio=bio, calendarId="c"
    )


CTO = _ex("exec-cto", "Priya Raman", "Chief Technology Officer", ["cybersecurity"], "security engineering")
CFO = _ex("exec-cfo", "Arjun Mehta", "Chief Financial Officer", ["budgeting"], "financial planning")
CHRO = _ex("exec-chro", "Neha Kapoor", "Chief Human Resources Officer", ["hiring"], "people")
ALL = [CTO, CFO, CHRO]

SETTINGS = Settings(
    _env_file=None, embed_floor=0.35, embed_only_threshold=0.55, llm_relevance_threshold=0.5, max_candidates=8
)


def _matcher(embedder=None, llm=None, **kw):
    return Matcher(embedder=embedder or FakeEmbedder(), llm=llm or FakeLLM(), settings=SETTINGS, **kw)


def test_semantic_path_uses_llm_and_candidates():
    llm = FakeLLM({"matches": [{"id": "exec-cto", "relevance": 0.92, "reason": "She runs security."}]})
    r = _matcher(llm=llm).search("stop phishing emails reaching staff", ALL)
    assert r.matched and r.method == "llm" and r.message is None
    assert [e.id for e in r.executives] == ["exec-cto"]
    assert r.executives[0].relevance == 0.92 and r.executives[0].reason == "She runs security."
    # Only the security exec cleared the embed floor, so only it was sent to the LLM
    assert "exec-cto" in llm.calls[0] and "exec-cfo" not in llm.calls[0]


def test_ids_outside_candidates_and_low_relevance_dropped_and_sorted():
    reply = {
        "matches": [
            {"id": "exec-cfo", "relevance": "0.7", "reason": "Budget owner."},
            {"id": "exec-ceo", "relevance": 0.99, "reason": "Made up."},
            {"id": "exec-cto", "relevance": 0.9, "reason": "Security owner."},
        ]
    }
    exs = [CTO, CFO]  # CHRO (and the invented CEO) are not in the list
    r = _matcher(llm=FakeLLM(reply)).search("budget for a security tool", exs)
    assert [e.id for e in r.executives] == ["exec-cto", "exec-cfo"]
    assert r.executives[1].relevance == pytest.approx(0.7)

    low = {"matches": [{"id": "exec-cto", "relevance": 0.2, "reason": "weak"}]}
    r2 = _matcher(llm=FakeLLM(low)).search("security", ALL)
    assert not r2.matched


def test_never_returns_excluded_caller():
    reply = {"matches": [{"id": "exec-cto", "relevance": 0.9, "reason": "x"}]}
    r = _matcher(llm=FakeLLM(reply)).search("security", [CFO, CHRO])
    assert not r.matched
    assert {e.id for e in r.executives} == {"exec-cfo", "exec-chro"}


def test_llm_failure_falls_back_to_embeddings():
    r = _matcher(llm=FakeLLM(fail=True)).search("phishing security", ALL)
    assert r.matched and r.method == "embedding"
    assert [e.id for e in r.executives] == ["exec-cto"]
    assert r.executives[0].reason == "Profile closely related to your topic"
    assert r.executives[0].relevance > 0.55


def test_embedding_failure_runs_llm_over_everyone():
    llm = FakeLLM({"matches": [{"id": "exec-chro", "relevance": 0.8, "reason": "Wellbeing."}]})
    r = _matcher(embedder=FakeEmbedder(fail=True), llm=llm).search("team is burned out", ALL)
    assert r.matched and r.method == "llm-only"
    assert [e.id for e in r.executives] == ["exec-chro"]
    assert all(e.executiveId in llm.calls[0] for e in ALL)


def test_everything_failing_returns_all_sorted_with_message():
    r = _matcher(embedder=FakeEmbedder(fail=True), llm=FakeLLM(fail=True)).search("anything", ALL)
    assert not r.matched and r.message == NO_MATCH_MESSAGE
    assert [e.name for e in r.executives] == ["Arjun Mehta", "Neha Kapoor", "Priya Raman"]
    assert all(e.relevance is None and e.reason is None for e in r.executives)


def test_llm_empty_list_means_no_match():
    r = _matcher(llm=FakeLLM({"matches": []})).search("asdf qwerty", ALL)
    assert not r.matched and r.message == NO_MATCH_MESSAGE and r.method == "llm"
    assert len(r.executives) == 3


def test_empty_executive_list():
    r = _matcher().search("security", [])
    expected = {"matched": False, "message": NO_MATCH_MESSAGE, "method": "none", "executives": []}
    assert r.model_dump() == expected


def test_stored_embeddings_used_and_cached():
    emb = FakeEmbedder()
    h = profile_hash(CTO.profile_text(), SETTINGS.ollama_embed_model)
    stored = {"exec-cto": (h, [1.0, 0.0, 0.0]), "exec-cfo": ("stale", [0.0, 0.0, 1.0])}
    m = _matcher(embedder=emb, stored_embeddings=lambda: stored)
    m.search("security", ALL)
    assert emb.doc_calls == 1  # CFO (stale hash) + CHRO embedded once together
    m.search("security", ALL)
    assert emb.doc_calls == 1  # cached
    assert m._cache[("exec-cto", h)] == [1.0, 0.0, 0.0]


@pytest.mark.parametrize(
    "data,expected",
    [
        ([{"id": "a", "relevance": 0.8, "reason": "r"}], [("a", 0.8, "r")]),
        ({"executives": [{"executiveId": "a", "score": "80%"}]}, [("a", 0.8, "")]),
        ({"matches": {"id": "a", "relevance": 9}}, [("a", 0.9, "")]),
        ({"a": 0.7}, [("a", 0.7, "")]),
        ({"matches": ["a"]}, [("a", 1.0, "")]),
        ({"matches": "nope"}, []),
    ],
)
def test_parse_matches_shapes(data, expected):
    assert parse_matches(data) == expected


def test_embedding_helpers():
    assert cosine([1, 0], [1, 0]) == pytest.approx(1.0)
    assert cosine([1, 0], [0, 1]) == pytest.approx(0.0)
    assert cosine([0, 0], [1, 0]) == 0.0
    assert profile_hash("x", "m1") != profile_hash("x", "m2")
    assert DOC_PREFIX == "search_document: " and QUERY_PREFIX == "search_query: "
