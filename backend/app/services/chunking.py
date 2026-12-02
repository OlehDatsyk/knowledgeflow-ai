"""Structure-aware chunking.

Strategy (see README "Chunking strategy"):
1. Chunks never cross a page/section boundary, so every chunk has exactly one page reference.
2. Text is split into units: paragraphs -> sentences (for long paragraphs) -> word-boundary
   windows (for very long sentences).
3. Units are packed greedily up to ``chunk_size`` characters; the next chunk starts with trailing
   whole units of the previous chunk totalling at most ``chunk_overlap`` characters.
4. Character offsets into the page text are kept so the viewer can highlight the exact passage.
5. Exact duplicate chunks inside a document (repeated headers/footers) are dropped.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

from app.services.extraction import Section

MIN_CHUNK_SIZE = 200
MAX_CHUNK_SIZE = 8000

_PARAGRAPH = re.compile(r"(?:(?!\n[ \t]*\n).)+", re.S)
_SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+")


@dataclass
class Chunk:
    chunk_index: int
    page_number: int
    section: str
    text: str
    char_start: int
    char_end: int
    content_hash: str
    token_estimate: int


def validate_chunking(chunk_size: int, chunk_overlap: int) -> None:
    if not MIN_CHUNK_SIZE <= chunk_size <= MAX_CHUNK_SIZE:
        raise ValueError(f"chunk_size must be between {MIN_CHUNK_SIZE} and {MAX_CHUNK_SIZE} characters")
    if not 0 <= chunk_overlap <= chunk_size // 2:
        raise ValueError("chunk_overlap must be between 0 and half of chunk_size")


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 4))


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _hard_split(text: str, start: int, end: int, size: int) -> list[tuple[int, int]]:
    spans = []
    while end - start > size:
        cut = start + size
        space = text.rfind(" ", start + size // 2, cut)
        if space > start:
            cut = space
        spans.append(_trim(text, start, cut))
        start = cut
    spans.append(_trim(text, start, end))
    return [s for s in spans if s[1] > s[0]]


def _units(text: str, size: int) -> list[tuple[int, int]]:
    units: list[tuple[int, int]] = []
    for para in _PARAGRAPH.finditer(text):
        p_start, p_end = _trim(text, para.start(), para.end())
        if p_end <= p_start:
            continue
        if p_end - p_start <= size:
            units.append((p_start, p_end))
            continue
        cursor = p_start
        for match in _SENTENCE_END.finditer(text, p_start, p_end):
            s_start, s_end = _trim(text, cursor, match.start())
            if s_end > s_start:
                units.extend(_hard_split(text, s_start, s_end, size))
            cursor = match.end()
        s_start, s_end = _trim(text, cursor, p_end)
        if s_end > s_start:
            units.extend(_hard_split(text, s_start, s_end, size))
    return units


def _pack(units: list[tuple[int, int]], size: int, overlap: int) -> list[tuple[int, int]]:
    chunks: list[tuple[int, int]] = []
    current: list[tuple[int, int]] = []
    for unit in units:
        if current and unit[1] - current[0][0] > size:
            chunks.append((current[0][0], current[-1][1]))
            keep: list[tuple[int, int]] = []
            for prev in reversed(current[1:]):
                if current[-1][1] - prev[0] > overlap:
                    break
                keep.insert(0, prev)
            if keep and unit[1] - keep[0][0] > size:
                keep = []
            current = keep
        current.append(unit)
    if current:
        chunks.append((current[0][0], current[-1][1]))
    return chunks


def chunk_sections(sections: list[Section], chunk_size: int, chunk_overlap: int) -> list[Chunk]:
    validate_chunking(chunk_size, chunk_overlap)
    chunks: list[Chunk] = []
    seen: set[str] = set()
    for section in sections:
        text = section.text
        for start, end in _pack(_units(text, chunk_size), chunk_size, chunk_overlap):
            body = text[start:end]
            digest = hashlib.sha256(" ".join(body.lower().split()).encode("utf-8")).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            chunks.append(
                Chunk(
                    chunk_index=len(chunks),
                    page_number=section.page_number,
                    section=section.title,
                    text=body,
                    char_start=start,
                    char_end=end,
                    content_hash=digest,
                    token_estimate=estimate_tokens(body),
                )
            )
    return chunks
