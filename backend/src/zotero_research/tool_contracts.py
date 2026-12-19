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

    def schema(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.arguments.model_json_schema(),
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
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


def validate_arguments(name: str, value: dict) -> dict:
    tool = TOOLS.get(name)
    if tool is None:
        raise ValueError("unknown_tool")
    try:
        result = tool.arguments.model_validate(value).model_dump()
    except ValidationError as exc:
        # Do not reflect arbitrary caller input or credentials in an error.
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]})
        raise ValueError("invalid_tool_arguments: " + ", ".join(fields)) from None
    if "query" in result and not result["query"].strip():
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
