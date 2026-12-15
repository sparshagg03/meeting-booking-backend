from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool

from app.deps import get_matcher, visible_executives
from app.matcher import Matcher
from app.schemas import Executive, ExecutiveOut, SearchRequest, SearchResponse

router = APIRouter(prefix="/executives", tags=["executives"])


@router.get("", response_model=list[ExecutiveOut])
def list_executives(execs: list[Executive] = Depends(visible_executives)):
    """All active executives except the caller."""
    return [ExecutiveOut.from_exec(e) for e in sorted(execs, key=lambda e: e.name)]


@router.post("/search", response_model=SearchResponse)
async def search(
    body: SearchRequest,
    execs: list[Executive] = Depends(visible_executives),
    matcher: Matcher = Depends(get_matcher),
):
    """Semantic topic match. The caller is already removed from `execs`."""
    return await run_in_threadpool(matcher.search, body.topic.strip(), execs)
