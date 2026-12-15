"""Evaluate the topic matcher against real Ollama using seed/executives.json (no AWS).

Usage:
    .venv\\Scripts\\python scripts\\eval_matcher.py [--model phi3:mini] [--embed-floor 0.35] ...
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.llm import ChatLLM  # noqa: E402
from app.matcher import Matcher  # noqa: E402
from app.schemas import Executive  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--model", help="override the chat model")
    p.add_argument("--no-fallback", action="store_true", help="do not fall back to another chat model")
    p.add_argument("--embed-floor", type=float)
    p.add_argument("--embed-only-threshold", type=float)
    p.add_argument("--llm-threshold", type=float)
    p.add_argument("--topics", default=str(ROOT / "tests" / "eval_topics.json"))
    p.add_argument("--seed", default=str(ROOT / "seed" / "executives.json"))
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING)

    overrides = {}
    if a.embed_floor is not None:
        overrides["embed_floor"] = a.embed_floor
    if a.embed_only_threshold is not None:
        overrides["embed_only_threshold"] = a.embed_only_threshold
    if a.llm_threshold is not None:
        overrides["llm_relevance_threshold"] = a.llm_threshold
    settings = get_settings().model_copy(update=overrides)

    executives = [Executive(**e) for e in json.loads(Path(a.seed).read_text(encoding="utf-8"))]
    cases = json.loads(Path(a.topics).read_text(encoding="utf-8"))
    llm = ChatLLM(settings, model=a.model, fallback_model="" if a.no_fallback else None)
    m = Matcher(llm=llm, settings=settings)

    tp = fp = fn = 0
    exact = 0
    nm_total = nm_ok = 0
    methods: dict[str, int] = {}
    times = []
    for case in cases:
        topic, expected = case["topic"], set(case["expected"])
        try:
            scores = {e.executiveId: s for e, s in m._rank(topic, executives)}
        except Exception:
            scores = {}
        t0 = time.perf_counter()
        r = m.search(topic, executives)
        dt = time.perf_counter() - t0
        times.append(dt)
        methods[r.method] = methods.get(r.method, 0) + 1
        got = {e.id for e in r.executives} if r.matched else set()
        tp += len(got & expected)
        fp += len(got - expected)
        fn += len(expected - got)
        exact += got == expected
        if not expected:
            nm_total += 1
            nm_ok += not got
        ok = "OK  " if got == expected else "MISS"
        sc = " ".join(f"{k.removeprefix('exec-')}={v:.2f}" for k, v in scores.items())
        print(f"{ok} [{r.method:9}] {dt:5.1f}s  {topic!r}")
        print(f"       expected={sorted(expected)} got={sorted(got)}  cos: {sc}")
        if r.matched:
            for e in r.executives:
                print(f"         - {e.id} {e.relevance}: {e.reason}")

    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    print("\n==== summary ====")
    print(f"chat model: {llm.last_model or llm.model}  embed: {settings.ollama_embed_model}")
    print(
        f"thresholds: embed_floor={settings.embed_floor} llm_relevance={settings.llm_relevance_threshold} "
        f"embed_only={settings.embed_only_threshold}"
    )
    print(f"cases: {len(cases)}  exact: {exact}/{len(cases)}  methods: {methods}")
    print(f"precision: {precision:.2f}  recall: {recall:.2f}  no-match accuracy: {nm_ok}/{nm_total}")
    print(f"latency: avg {sum(times) / len(times):.1f}s  max {max(times):.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
