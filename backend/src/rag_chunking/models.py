from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class ParsedElement:
    element_id: str
    element_index: int
    element_type: str
    family: str
    text: str
    raw_text: str = ""
    normalized_text: str = ""
    normalization_changes: list[dict[str, Any]] = field(default_factory=list)
    quality_flags: list[dict[str, Any]] = field(default_factory=list)
    page_start: int | None = None
    page_end: int | None = None
    pages: list[int] = field(default_factory=list)
    bboxes: list[dict[str, Any]] = field(default_factory=list)
    heading_path: list[str] = field(default_factory=list)
    docling_ref: str | None = None
    source_element_ids: list[str] = field(default_factory=list)
    docling_refs: list[str] = field(default_factory=list)
    source_components: list[dict[str, Any]] = field(default_factory=list)
    content_layer: str | None = None
    excluded_from_chunking: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceFragment:
    element_id: str
    element_index: int
    element_type: str
    text: str
    raw_text: str
    normalized_text: str
    page_start: int | None
    page_end: int | None
    pages: list[int]
    bboxes: list[dict[str, Any]]
    heading_path: list[str]
    docling_ref: str | None
    source_element_ids: list[str] = field(default_factory=list)
    docling_refs: list[str] = field(default_factory=list)
    normalization_changes: list[dict[str, Any]] = field(default_factory=list)
    quality_flags: list[dict[str, Any]] = field(default_factory=list)
    raw_span: list[int] = field(default_factory=list)
    normalized_span: list[int] = field(default_factory=list)
    sentence_split: bool = False
    split_group: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Chunk:
    chunk_id: str
    document_id: str
    document_name: str
    source_path: str
    source_sha256: str
    chunk_index: int
    content: str
    raw_text: str
    normalized_text: str
    token_count: int
    page_start: int | None
    page_end: int | None
    pages: list[int]
    prev_chunk_id: str | None
    next_chunk_id: str | None
    element_types: list[str]
    element_ids: list[str]
    heading_path: list[str]
    bboxes: list[dict[str, Any]]
    source_fragments: list[SourceFragment]
    anomalies: list[str]
    quality_flags: list[dict[str, Any]]
    tokenizer: str
    tokenizer_version: str
    chunking_version: str
    overlap_tokens: int = 0
    embedding_text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["source_fragments"] = [item.to_dict() for item in self.source_fragments]
        return result

