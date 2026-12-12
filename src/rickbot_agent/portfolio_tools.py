"""Direct read-only Firestore tools for querying Dazbo's portfolio.

Replaces the slow double-LLM File Search Store RAG path on the Dazbo persona with:
1. `search_dazbo_portfolio`: Concurrent Firestore load cached in RAM for 5 minutes
   (< 5 ms warm searches) with exact substring + scored token-overlap fallback.
2. `get_dazbo_portfolio_item`: Surgical read of a single allowlisted document
   (`projects`, `blogs`, `videos`, or `content`, e.g. `content/about`).

Authenticates via Application Default Credentials (ADC) against `PORTFOLIO_PROJECT_ID`
(default: `dazbo-portfolio`), requiring only read-only `roles/datastore.viewer`.
"""

from __future__ import annotations

import asyncio
import itertools
import re
import time
import weakref
from typing import Any

from google.cloud import firestore_v1 as firestore

from rickbot_utils.config import config, logger

PORTFOLIO_CACHE_TTL_SECONDS = 300.0
_FIRESTORE_TIMEOUT_SECONDS = 10.0
_MAX_SEARCH_RESULTS = 15
_MAX_SNIPPET_CHARS = 220
_MAX_SEARCH_CHARS = 4_000
_MAX_DOCUMENT_CHARS = 12_000
_ALLOWED_COLLECTIONS = frozenset({"projects", "blogs", "videos", "content"})
_COLLECTION_PROJECTION: dict[str, tuple[str, ...]] = {
    "projects": ("title", "description", "tags", "repo_url", "demo_url", "is_private"),
    "blogs": ("title", "summary", "ai_summary", "tags", "url", "is_private"),
    "videos": ("title", "description", "video_url", "publish_date", "is_private"),
}

_STOP_WORDS = frozenset(
    {
        "an",
        "as",
        "at",
        "be",
        "by",
        "do",
        "if",
        "in",
        "is",
        "it",
        "my",
        "no",
        "of",
        "on",
        "or",
        "so",
        "to",
        "up",
        "we",
        "the",
        "and",
        "for",
        "with",
        "any",
        "has",
        "got",
        "about",
        "what",
        "how",
        "does",
        "from",
        "that",
        "this",
        "into",
        "are",
        "you",
        "your",
        "his",
        "her",
    }
)

_portfolio_cache: tuple[str, float, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]] | None = None
_cache_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
_async_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, tuple[str, firestore.AsyncClient]] = (
    weakref.WeakKeyDictionary()
)


def clear_portfolio_cache() -> None:
    """Clear the in-memory portfolio cache (primarily for tests)."""
    global _portfolio_cache
    _portfolio_cache = None


def _get_cache_lock() -> asyncio.Lock:
    """Return a per-event-loop lock to deduplicate concurrent cold-cache fetches."""
    loop = asyncio.get_running_loop()
    lock = _cache_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _cache_locks[loop] = lock
    return lock


def _get_portfolio_client() -> firestore.AsyncClient:
    """Return a per-event-loop AsyncClient bound to the configured portfolio GCP project."""
    project_id = config.portfolio_project_id
    loop = asyncio.get_running_loop()
    cached = _async_clients.get(loop)
    if cached is not None and cached[0] == project_id:
        return cached[1]
    client = firestore.AsyncClient(project=project_id)
    _async_clients[loop] = (project_id, client)
    return client


async def _fetch_collection(db: firestore.AsyncClient, collection_name: str) -> list[dict[str, Any]]:
    """Stream public metadata/summary fields from a Firestore collection into plain dicts with `id`."""
    items: list[dict[str, Any]] = []
    collection_ref = db.collection(collection_name)
    fields = _COLLECTION_PROJECTION.get(collection_name)
    query = collection_ref.select(fields) if fields else collection_ref
    async for snap in query.stream():
        data = snap.to_dict() or {}
        if bool(data.get("is_private")):
            continue
        data["id"] = snap.id
        items.append(data)
    return items


async def _load_portfolio_items(
    db: firestore.AsyncClient,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Load projects, public blogs, and videos concurrently with a 5-minute TTL cache."""
    global _portfolio_cache
    project_id = config.portfolio_project_id
    now = time.monotonic()
    if _portfolio_cache is not None and _portfolio_cache[0] == project_id and now < _portfolio_cache[1]:
        return _portfolio_cache[2], _portfolio_cache[3], _portfolio_cache[4]

    async with _get_cache_lock():
        now = time.monotonic()
        if _portfolio_cache is not None and _portfolio_cache[0] == project_id and now < _portfolio_cache[1]:
            return _portfolio_cache[2], _portfolio_cache[3], _portfolio_cache[4]

        async with asyncio.timeout(_FIRESTORE_TIMEOUT_SECONDS):
            projects, blogs, videos = await asyncio.gather(
                _fetch_collection(db, "projects"),
                _fetch_collection(db, "blogs"),
                _fetch_collection(db, "videos"),
            )
        _portfolio_cache = (project_id, now + PORTFOLIO_CACHE_TTL_SECONDS, projects, blogs, videos)
        logger.debug(
            f"Cached {len(projects)} projects, {len(blogs)} blogs, and {len(videos)} videos from {project_id}"
        )
        return projects, blogs, videos


def _format_tags(raw_tags: Any) -> str:
    if isinstance(raw_tags, list):
        return ", ".join(str(t) for t in raw_tags if t)
    return ""


def _truncate_snippet(value: Any, max_chars: int = _MAX_SNIPPET_CHARS) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= max_chars:
        return text
    cutoff = max_chars - 3
    truncated = text[:cutoff]
    if " " in truncated:
        truncated = truncated.rsplit(" ", 1)[0]
    return truncated.rstrip() + "..."


def _format_project(project: dict[str, Any]) -> str:
    url = project.get("repo_url") or project.get("demo_url") or "No URL"
    return (
        f"[Project] ID: {project.get('id')} | Title: {project.get('title', '')} | "
        f"Desc: {_truncate_snippet(project.get('description'))} (URL: {url}, Tags: {_format_tags(project.get('tags'))})"
    )


def _format_blog(blog: dict[str, Any], *, use_ai_summary: bool = False) -> str:
    ai_summary = str(blog.get("ai_summary") or "")
    summary = str(blog.get("summary") or "")
    url = blog.get("url") or "No URL"
    tags = _format_tags(blog.get("tags"))
    if use_ai_summary and ai_summary:
        return (
            f"[Blog] ID: {blog.get('id')} | Title: {blog.get('title', '')} | "
            f"AI Summary: {_truncate_snippet(ai_summary)} (URL: {url}, Tags: {tags})"
        )
    return (
        f"[Blog] ID: {blog.get('id')} | Title: {blog.get('title', '')} | "
        f"Summary: {_truncate_snippet(summary)} (URL: {url}, Tags: {tags})"
    )


def _format_video(video: dict[str, Any]) -> str:
    return (
        f"[Video] ID: {video.get('id')} | Title: {video.get('title', '')} | "
        f"Desc: {_truncate_snippet(video.get('description'))} (URL: {video.get('video_url', 'No URL')}, "
        f"Date: {video.get('publish_date', '')})"
    )


def _tokenize_query(query_lower: str) -> list[str]:
    """Split a query into unique meaningful tokens for multi-word fallback matching."""
    seen: set[str] = set()
    tokens: list[str] = []
    for token in re.findall(r"[a-z0-9]+", query_lower):
        if len(token) >= 2 and token not in _STOP_WORDS and token not in seen:
            seen.add(token)
            tokens.append(token)
    return tokens


def _score_tokens(tokens: list[str], fields: list[str]) -> int:
    """Count distinct query tokens matched across the item's text fields.

    Short tokens (<= 3 chars, e.g. 'ai', 'go', 'adk') require whole-word matches
    to avoid false positives like 'ai' matching 'container' or 'detail'.
    """
    combined = " ".join(f.lower() for f in fields if f)
    words = set(re.findall(r"[a-z0-9]+", combined))
    return sum(1 for token in tokens if (token in words if len(token) <= 3 else token in combined))


async def search_dazbo_portfolio(query: str) -> str:
    """Search Dazbo's Firestore portfolio (projects, public blogs, and videos).

    Use for broad discovery, topic searches, and counting items. Returns concise
    summaries with document IDs that can be passed to `get_dazbo_portfolio_item`
    when full blog or project details are needed.

    Args:
        query: Search term or topic (e.g. "gemini", "adk", "cloud run", "terraform").
    """
    logger.debug(f"Searching Dazbo portfolio for: {query}")
    try:
        db = _get_portfolio_client()
        projects, blogs, videos = await _load_portfolio_items(db)
    except Exception as e:
        logger.warning(f"Failed to query Dazbo portfolio Firestore ({config.portfolio_project_id}): {e}")
        return "PORTFOLIO_UNAVAILABLE: Could not access Dazbo's portfolio database. Fall back to SearchAgent if needed."

    project_hits: list[str] = []
    blog_hits: list[str] = []
    video_hits: list[str] = []
    seen_keys: set[tuple[str, str]] = set()
    query_lower = query.lower().strip()

    for p in projects:
        title = str(p.get("title") or "")
        desc = str(p.get("description") or "")
        tags = _format_tags(p.get("tags"))
        if query_lower in title.lower() or query_lower in tags.lower() or query_lower in desc.lower():
            seen_keys.add(("project", str(p.get("id") or "")))
            project_hits.append(_format_project(p))

    for b in blogs:
        title = str(b.get("title") or "")
        summary = str(b.get("summary") or "")
        ai_summary = str(b.get("ai_summary") or "")
        tags = _format_tags(b.get("tags"))
        if query_lower in title.lower() or query_lower in tags.lower() or query_lower in summary.lower():
            seen_keys.add(("blog", str(b.get("id") or "")))
            blog_hits.append(_format_blog(b, use_ai_summary=not bool(summary.strip())))
        elif ai_summary and query_lower in ai_summary.lower():
            seen_keys.add(("blog", str(b.get("id") or "")))
            blog_hits.append(_format_blog(b, use_ai_summary=True))

    for v in videos:
        title = str(v.get("title") or "")
        desc = str(v.get("description") or "")
        if query_lower in title.lower() or query_lower in desc.lower():
            seen_keys.add(("video", str(v.get("id") or "")))
            video_hits.append(_format_video(v))

    # Interleave exact hits across collections so broad queries don't starve blogs/videos
    results: list[str] = [
        hit
        for group in itertools.zip_longest(project_hits, blog_hits, video_hits)
        for hit in group
        if hit is not None
    ]

    # Supplement with token-overlap scoring when no exact hits exist, or when a multi-token
    # query returned fewer than _MAX_SEARCH_RESULTS exact hits.
    matched_count = len(results)
    tokens = _tokenize_query(query_lower)
    if tokens and (not results or (len(tokens) > 1 and len(results) < _MAX_SEARCH_RESULTS)):
        scored: list[tuple[int, str, str]] = []
        for p in projects:
            if ("project", str(p.get("id") or "")) in seen_keys:
                continue
            score = _score_tokens(
                tokens, [str(p.get("title") or ""), _format_tags(p.get("tags")), str(p.get("description") or "")]
            )
            if score > 0:
                scored.append((score, str(p.get("title") or "").lower(), _format_project(p)))
        for b in blogs:
            if ("blog", str(b.get("id") or "")) in seen_keys:
                continue
            score = _score_tokens(
                tokens,
                [
                    str(b.get("title") or ""),
                    _format_tags(b.get("tags")),
                    str(b.get("summary") or ""),
                    str(b.get("ai_summary") or ""),
                ],
            )
            if score > 0:
                scored.append(
                    (
                        score,
                        str(b.get("title") or "").lower(),
                        _format_blog(b, use_ai_summary=not bool(str(b.get("summary") or "").strip())),
                    )
                )
        for v in videos:
            if ("video", str(v.get("id") or "")) in seen_keys:
                continue
            score = _score_tokens(tokens, [str(v.get("title") or ""), str(v.get("description") or "")])
            if score > 0:
                scored.append((score, str(v.get("title") or "").lower(), _format_video(v)))
        scored.sort(key=lambda item: (-item[0], item[1]))
        matched_count = len(results) + len(scored)
        remaining = _MAX_SEARCH_RESULTS - len(results)
        results.extend(item[2] for item in scored[:remaining])

    total_count = len(projects) + len(blogs) + len(videos)
    counts_summary = (
        f"Portfolio totals: {len(projects)} projects, {len(blogs)} blogs, "
        f"{len(videos)} videos ({total_count} public items total)"
    )
    if not results:
        return f"NOT_FOUND: No projects, blogs, or videos matched '{query}'. ({counts_summary}.)"

    truncated_notice = ""
    if matched_count > _MAX_SEARCH_RESULTS:
        results = results[:_MAX_SEARCH_RESULTS]
        truncated_notice = f" Showing first {_MAX_SEARCH_RESULTS} of {matched_count}."

    header = f"Found {matched_count} matching items ({counts_summary}).{truncated_notice}"
    rendered = header + "\n" + "\n".join(results)
    if len(rendered) > _MAX_SEARCH_CHARS:
        rendered = rendered[:_MAX_SEARCH_CHARS] + "\n... [truncated]"
    return rendered


async def get_dazbo_portfolio_item(collection: str, doc_id: str) -> str:
    """Retrieve the full contents of a specific document from Dazbo's Firestore portfolio.

    Args:
        collection: One of "projects", "blogs", "videos", or "content".
        doc_id: The Firestore document ID (e.g. "about" for collection "content",
            or an ID returned by `search_dazbo_portfolio`).
    """
    collection_clean = collection.strip().lower()
    doc_id_clean = doc_id.strip()

    if collection_clean not in _ALLOWED_COLLECTIONS:
        return f"INVALID_COLLECTION: '{collection}' is not allowed. Use one of: {sorted(_ALLOWED_COLLECTIONS)}."
    if (
        not doc_id_clean
        or doc_id_clean in {".", ".."}
        or "/" in doc_id_clean
        or "\\" in doc_id_clean
        or ".." in doc_id_clean
        or (doc_id_clean.startswith("__") and doc_id_clean.endswith("__"))
    ):
        return "INVALID_DOC_ID: Document ID must be a valid non-empty single segment."

    try:
        db = _get_portfolio_client()
        async with asyncio.timeout(_FIRESTORE_TIMEOUT_SECONDS):
            snap = await db.collection(collection_clean).document(doc_id_clean).get()
    except Exception as e:
        logger.warning(f"Failed reading {collection_clean}/{doc_id_clean} from {config.portfolio_project_id}: {e}")
        return "PORTFOLIO_UNAVAILABLE: Could not read portfolio document."

    not_found = f"NOT_FOUND: Document '{collection_clean}/{doc_id_clean}' does not exist."
    if not snap.exists:
        return not_found

    data = snap.to_dict() or {}
    if bool(data.get("is_private")):
        return not_found

    lines: list[str] = [f"Document: {collection_clean}/{doc_id_clean}"]
    for key in ("title", "date", "publish_date", "platform", "url", "repo_url", "demo_url", "video_url"):
        val = data.get(key)
        if val:
            lines.append(f"{key}: {val}")
    if data.get("tags"):
        lines.append(f"tags: {_format_tags(data.get('tags'))}")
    for body_key in ("summary", "ai_summary", "description", "markdown_content", "content", "bio", "body"):
        val = data.get(body_key)
        if isinstance(val, str) and val.strip():
            lines.append(f"\n--- {body_key} ---\n{val.strip()}")

    rendered = "\n".join(lines)
    if len(rendered) > _MAX_DOCUMENT_CHARS:
        rendered = rendered[:_MAX_DOCUMENT_CHARS] + "\n... [truncated]"
    return rendered
