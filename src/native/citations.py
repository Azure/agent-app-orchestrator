"""Attach indexed document paths to Foundry Azure AI Search citations.

The Foundry azure_ai_search tool returns the Search service root as every citation
url, even when the index has a document url field. The tool output, which Agent
Framework keeps only in raw representations, lists each retrieved document's
title and filepath. This maps citations to that filepath so clients can link the
document through their own authorized download path.
"""

import json
import re
from collections.abc import Iterator
from typing import Any

MAX_DOCUMENTS = 100
MAX_ANNOTATIONS = 200
MAX_TITLE_CHARS = 300
MAX_FILEPATH_CHARS = 1024
_MAX_DEPTH = 6
_DOC_N = re.compile(r"doc_(\d+)")
_UNSAFE = re.compile(r"[%\\?#\x00-\x1f\x7f]")


def safe_filepath(value: Any) -> str | None:
    """Return a relative blob path or None; tool output is untrusted."""
    if not isinstance(value, str) or not value or len(value) > MAX_FILEPATH_CHARS:
        return None
    if value.startswith("/") or "://" in value or _UNSAFE.search(value):
        return None
    if any(segment in {"", ".", ".."} for segment in value.split("/")):
        return None
    return value


def _search_outputs(value: Any, depth: int = 0, seen: set[int] | None = None) -> Iterator[Any]:
    seen = set() if seen is None else seen
    if value is None or depth > _MAX_DEPTH or id(value) in seen or isinstance(value, (str, bytes, int, float)):
        return
    seen.add(id(value))
    kind = value.get("type") if isinstance(value, dict) else getattr(value, "type", None)
    if kind == "azure_ai_search_call_output":
        yield value.get("output") if isinstance(value, dict) else getattr(value, "output", None)
        return
    if isinstance(value, (list, tuple)):
        for item in value[:MAX_ANNOTATIONS]:
            yield from _search_outputs(item, depth + 1, seen)
        return
    for name in ("raw_representation", "output", "item"):
        child = value.get(name) if isinstance(value, dict) else getattr(value, name, None)
        if child is not None:
            yield from _search_outputs(child, depth + 1, seen)


def search_documents(result: Any) -> list[tuple[str, str | None]]:
    """Ordered (title, filepath) pairs from every Search call in the raw response."""
    documents: list[tuple[str, str | None]] = []
    for output in _search_outputs(getattr(result, "raw_representation", None)):
        if isinstance(output, str):
            try:
                output = json.loads(output)
            except ValueError:
                continue
        items = output.get("documents") if isinstance(output, dict) else None
        for item in items if isinstance(items, list) else []:
            if len(documents) >= MAX_DOCUMENTS:
                return documents
            if isinstance(item, dict) and isinstance(item.get("title"), str):
                documents.append((item["title"][:MAX_TITLE_CHARS], item.get("filepath")))
    return documents


def _filepath_for(title: Any, documents: list[tuple[str, str | None]], by_title: dict[str, set[str | None]]) -> str | None:
    if not isinstance(title, str):
        return None
    match = _DOC_N.fullmatch(title)
    if match:
        index = int(match.group(1))
        return safe_filepath(documents[index][1]) if index < len(documents) else None
    candidates = by_title.get(title[:MAX_TITLE_CHARS], set())
    # Ambiguous titles stay unlinked: a wrong document link is worse than none.
    return safe_filepath(next(iter(candidates))) if len(candidates) == 1 else None


def with_document_filepaths(result: Any) -> Any:
    """Add additional_properties.filepath to citations that map to exactly one document."""
    messages = getattr(result, "messages", None)
    if not messages:
        return result
    documents = search_documents(result)
    if not documents:
        return result
    by_title: dict[str, set[str | None]] = {}
    for title, filepath in documents:
        by_title.setdefault(title, set()).add(filepath)
    processed = 0
    for message in messages:
        for content in message.contents:
            annotations = getattr(content, "annotations", None) or []
            for annotation in annotations:
                if processed >= MAX_ANNOTATIONS:
                    return result
                processed += 1
                if not isinstance(annotation, dict) or annotation.get("type") not in {"citation", "url_citation"}:
                    continue
                filepath = _filepath_for(annotation.get("title"), documents, by_title)
                if filepath:
                    properties = annotation.get("additional_properties")
                    annotation["additional_properties"] = {
                        **(properties if isinstance(properties, dict) else {}), "filepath": filepath,
                    }
    return result
