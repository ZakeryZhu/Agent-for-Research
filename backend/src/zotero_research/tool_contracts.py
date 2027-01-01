"""One bounded, model-free tool contract shared by HTTP, MCP and the CLI."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

Identifier = Annotated[str, Field(min_length=1, max_length=180)]


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ListArguments(Arguments):
    offset: int = Field(default=0, ge=0, le=100000)
    limit: int = Field(default=20, ge=1, le=50)


class SearchArguments(Arguments):
    query: str = Field(min_length=1, max_length=1000)
    mode: Literal["all", "metadata", "fulltext"] = "all"
    document_id: Identifier | None = None
    limit: int = Field(default=10, ge=1, le=20)
    offset: int = Field(
        default=0,
        ge=0,
        le=20,
        description="Rank within the same top-limit results. Use next_offset without changing limit.",
    )


class DocumentArguments(Arguments):
    document_id: Identifier


class CitationArguments(Arguments):
    document_id: Identifier | None = None
    chunk_id: Identifier | None = None


class ReadArguments(DocumentArguments):
    offset: int = Field(default=0, ge=0, le=100000)
    limit: int = Field(default=5, ge=1, le=10)


class ChunkArguments(Arguments):
    chunk_id: Identifier
    offset: int = Field(default=0, ge=0)
    max_chars: int = Field(default=12000, ge=1, le=24000)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: type[Arguments]
    online: bool = False

    def schema(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.arguments.model_json_schema(),
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": self.online,
            },
        }


TOOLS = {
    tool.name: tool
    for tool in (
        Tool(
            "library_status",
            "Report authorized library coverage and indexing gaps. No model calls.",
            Arguments,
        ),
        Tool(
            "library_list",
            "List authorized Zotero PDF attachments with stable document IDs and text availability. Paginated; metadata is not full-text evidence.",
            ListArguments,
        ),
        Tool(
            "library_search",
            "Search authorized Zotero metadata and already indexed full text locally. Returns separate metadata candidates and page-located evidence. No embedding, reranking or model API calls; missing text is reported in coverage.",
            SearchArguments,
        ),
        Tool(
            "document_read",
            "Read cached document chunks with physical PDF page numbers. Continue at the returned next_offset, even when fewer chunks than requested fit. Use chunk_read for each chunk's own next_offset. Does not trigger OCR or parse unprocessed PDFs.",
            ReadArguments,
        ),
        Tool(
            "chunk_read",
            "Read a full cached evidence chunk in bounded character slices. Follow next_offset until null. Physical PDF pages are one-based.",
            ChunkArguments,
        ),
        Tool(
            "citation_get",
            "Get original Zotero metadata for one authorized document. Supply exactly one document_id or chunk_id from a reading result. Metadata is not independently verified.",
            CitationArguments,
        ),
    )
}


class TraceArguments(Arguments):
    seed: str = Field(default="", max_length=300)
    direction: Literal["citations", "references", "both"] = "citations"
    depth: int = Field(default=1, ge=1, le=3)
    limit: int = Field(default=3, ge=1, le=10)
    branches: int = Field(default=1, ge=1, le=3)
    offset: int = Field(default=0, ge=0, le=70)


# These tools exist only in an explicitly requested, online citation turn.
# Standalone MCP/CLI sessions keep the six local tools and no network access.
CITATION_TOOLS = {
    tool.name: tool
    for tool in (
        Tool(
            "trace_citations",
            "Look up OpenAlex citation edges. Omit seed for the single selected paper, or give its document_id, DOI, precise title, W ID or 〔网N〕. citations = who cites it, references = what it cites. Repeat identical arguments with next_offset for more edges. Metadata only. Use your own web tools for full text and quotation checks.",
            TraceArguments,
            True,
        ),
    )
}


class PublicPaperArguments(Arguments):
    selection: Literal["choose_one", "specific", "multiple", "unspecified"] = Field(
        default="unspecified",
        exclude_if=lambda s: s == "unspecified",
        description="choose_one for any one eligible paper, specific for a fixed paper, multiple for several.",
    )
    title: str = Field(min_length=8, max_length=600)
    url: str = Field(min_length=12, max_length=1200)
    offset: int = Field(default=0, ge=0, le=520000)


PUBLIC_PAPER = Tool(
    "read_public_paper",
    "Read a public research paper without a browser. For a browser result try "
    "its authorized full text or PDF there first. Use its exact title and "
    "observed public HTTPS PDF or article URL. No signed URLs, query strings, "
    "or credentials. Repeat with identical title and URL and the returned "
    "next_offset until null. Only verified_text contains evidence. "
    "If unavailable use your own authorized reader, never a shell download.",
    PublicPaperArguments,
    True,
)


class AgyPaperArguments(Arguments):
    selection: Literal["choose_one", "specific", "multiple", "unspecified"] = Field(
        default="unspecified",
        exclude_if=lambda s: s == "unspecified",
        description="choose_one for any one eligible paper, specific for a fixed paper, multiple for several.",
    )
    query: str = Field(default="", max_length=100)
    page: int = Field(default=1, ge=1, exclude_if=lambda p: p == 1)
    index: int = Field(default=0, ge=0, le=20)
    offset: int = Field(default=0, ge=0, le=500000)
    public_links: list[Annotated[str, Field(min_length=10, max_length=1024)]] = Field(
        default_factory=list, max_length=3, exclude_if=lambda links: not links
    )


# Never advertised by standalone MCP or the other client adapters. A live
# Antigravity reading turn owns its candidates. Search leads never enter Chrome.
AGY_PAPER = Tool(
    "agy_read_paper",
    "For citing papers call trace_citations first, then use {} to read one "
    "verified full paper from the shortlist. Only on search_public_sources, "
    "send public_links (up to three public HTTPS PDFs or author publication pages "
    "from native search), or {} to continue in managed Chrome. For a requested Chrome site "
    "send a short public topic query, then use the returned page and 1-based index. "
    "To see more returned candidates pass next_page as page, without index. "
    "Follow next_offset for more text. A blocked result is final.",
    AgyPaperArguments,
    True,
)


def validate_arguments(name: str, value: dict) -> dict:
    tool = (
        PUBLIC_PAPER
        if name == PUBLIC_PAPER.name
        else AGY_PAPER
        if name == AGY_PAPER.name
        else TOOLS.get(name) or CITATION_TOOLS.get(name)
    )
    if tool is None:
        raise ValueError("unknown_tool")
    try:
        result = tool.arguments.model_validate(value).model_dump()
    except ValidationError as exc:
        # Do not reflect arbitrary caller input or credentials in an error.
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]})
        raise ValueError("invalid_tool_arguments: " + ", ".join(fields)) from None
    if name != AGY_PAPER.name and "query" in result and not result["query"].strip():
        raise ValueError("query_must_not_be_blank")
    if name == "citation_get":
        result = {
            key: identifier
            for key, identifier in result.items()
            if identifier is not None
        }
        if len(result) != 1:
            raise ValueError("citation_get_requires_one_document_id_or_chunk_id")
    return result
