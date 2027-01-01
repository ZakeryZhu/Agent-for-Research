"""Real local indexes and HTTP routes; no model, OCR or embedding credentials."""

import json
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from zotero_research.api import create_app
from zotero_research.indexing import StagedWorker, store_text
from zotero_research.paths import profile
from zotero_research.research_tools import ResearchTools
from zotero_research.runtime import ProfileRuntime


@pytest.fixture
def literature(tmp_path, monkeypatch):
    with patch.object(StagedWorker, "start"):
        rt = ProfileRuntime(profile("mcp-test-profile"), "mcp-test-profile")
    rt.registry.authorize([{"library_id": 1}], True)
    pdf = tmp_path / "fixture.pdf"
    pdf.write_bytes(b"%PDF-1.7 fixture only")
    record = dict(
        path=str(pdf),
        library_id=1,
        item_key="PAPER001",
        attachment_key="PDF00001",
        title="上下文与记忆",
        authors=["测试作者"],
        year="2026",
        abstract="metadata-only-orchid",
        collections=["COL00001"],
    )
    rt.registry.reconcile([record])
    claimed = rt.registry.claim(False)
    rows = []
    for index, text in enumerate(
        ["正文中的海洋记忆与上下文。", "第二页：ocean evidence " + "长文" * 4000]
    ):
        rows.append(
            dict(
                document_id="doc_mcp_fixture",
                document_name="fixture.pdf",
                source_path=str(pdf),
                source_sha256="a" * 64,
                chunking_version="test-v1",
                chunk_id=f"mcp_chunk_{index}",
                chunk_index=index,
                raw_text=text,
                normalized_text=text,
                token_count=20,
                page_start=index + 1,
                page_end=index + 1,
                pages=[index + 1],
                bboxes=[],
                element_ids=[],
                source_fragments=[],
                prev_chunk_id="mcp_chunk_0" if index else None,
                next_chunk_id=None if index else "mcp_chunk_1",
            )
        )
    store_text(rt.base_rag(), rows)
    rt.registry.publish(
        claimed,
        "parsed",
        text_id="doc_mcp_fixture",
        document_id="doc_mcp_fixture",
        sha256="a" * 64,
    )
    rt.worker.process(rt.registry.claim(False))  # Build the existing local FTS index.

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "Research tools must not start a model, embedding or PDF job"
        )

    monkeypatch.setattr(rt, "service", forbidden)
    monkeypatch.setattr(rt, "embedder", forbidden)
    monkeypatch.setattr(rt.worker, "quick", forbidden)
    yield rt, record, rows
    rt.worker.close()


def test_search_read_and_cite_preserve_evidence_without_model_calls(literature):
    rt, _, rows = literature
    tools = ResearchTools(rt)
    listed = tools.call("library_list", {})
    assert listed["documents"][0]["title"] == "上下文与记忆"
    assert str(rt.directory) not in json.dumps(listed)
    assert tools.call("library_status", {})["model_calls"] is False
    meta = tools.call("library_search", {"query": "metadata-only-orchid"})
    assert meta["metadata_candidates"][0]["evidence_type"] == "metadata_only"
    assert not meta["fulltext_hits"]
    search = tools.call("library_search", {"query": "ocean", "mode": "fulltext"})
    assert search["fulltext_hits"][0]["pages"] == [2]
    first = tools.call("document_read", {"document_id": "doc_mcp_fixture", "limit": 1})
    assert first["chunks"][0]["text"] == rows[0]["normalized_text"]
    assert first["next_offset"] == 1
    second = tools.call(
        "document_read", {"document_id": "doc_mcp_fixture", "offset": 1}
    )
    assert second["next_offset"] is None
    assert second["chunks"][0]["next_offset"] == 6000
    tail = tools.call("chunk_read", {"chunk_id": "mcp_chunk_1", "offset": 6000})
    assert second["chunks"][0]["text"] + tail["text"] == rows[1]["normalized_text"]
    assert tail["next_offset"] is None
    cite = tools.call("citation_get", {"document_id": "doc_mcp_fixture"})
    assert cite["provenance"] == "zotero_metadata"
    assert cite["independently_verified"] is False
    assert cite["records"][0]["source"]["attachment_key"] == "PDF00001"
    assert tools.call("citation_get", {"chunk_id": "mcp_chunk_0"}) == cite
    with pytest.raises(ValueError, match="not_authorized"):
        tools.call("citation_get", {"chunk_id": "doc_mcp_fixture_chunk_nonexistent"})


@pytest.mark.parametrize(
    "fields,expected",
    [
        ({"DOI": "10.1177/1461445606061881"}, "10.1177/1461445606061881"),
        ({"doi": "10.1000/Legacy"}, "10.1000/Legacy"),
        (
            {"DOI": " 10.48550/arXiv.1706.03762 ", "doi": "old"},
            "10.48550/arXiv.1706.03762",
        ),
        ({"DOI": "  ", "doi": "10.1000/Fallback"}, "10.1000/Fallback"),
        ({"DOI": None, "doi": " "}, None),
        ({}, None),
    ],
)
def test_citation_get_doi_from_synced_metadata(literature, fields, expected):
    rt, record, _ = literature
    rt.registry.reconcile([record | fields])
    tools = ResearchTools(rt)
    for args in ({"document_id": "doc_mcp_fixture"}, {"chunk_id": "mcp_chunk_0"}):
        citation = tools.call("citation_get", args)
        metadata = citation["records"][0]["metadata"]
        assert "DOI" not in metadata
        assert "path" not in metadata
        if expected is None:
            assert "doi" not in metadata
        else:
            assert metadata["doi"] == expected


def test_citation_doi_survives_chat_compaction(literature):
    from zotero_research.client_results import INLINE_BYTES, inline_json, inline_result

    rt, record, _ = literature
    doi = "10.48550/arXiv.1706.03762"
    # At the inline limit the authors fit alone but leave no room for the DOI.
    authors = [f"Researcher {i:04d} A" for i in range(287)]
    rt.registry.reconcile([record | {"DOI": doi, "authors": authors}])
    tools = ResearchTools(rt)
    for args in ({"document_id": "doc_mcp_fixture"}, {"chunk_id": "mcp_chunk_0"}):
        citation = tools.call("citation_get", args)
        assert citation["records"][0]["metadata"]["authors"] == authors
        page = inline_result("citation_get", citation, 0)
        assert page["metadata_truncated"] and page["record_count"] == 1
        assert len(inline_json(page).encode()) <= INLINE_BYTES
        assert page["records"][0]["metadata"]["doi"] == doi
        assert page["records"][0]["source"]["document_id"] == "doc_mcp_fixture"
        assert not page["independently_verified"]


def test_revoked_sources_and_other_profiles_cannot_be_read(literature):
    rt, _, _ = literature
    tools = ResearchTools(rt)
    rt.registry.reconcile([])
    assert tools.call("library_list", {})["documents"] == []
    assert tools.call("library_search", {"query": "ocean"})["fulltext_hits"] == []
    with pytest.raises(ValueError, match="not_authorized"):
        tools.call("document_read", {"document_id": "doc_mcp_fixture"})
    with pytest.raises(ValueError, match="not_authorized"):
        tools.call("chunk_read", {"chunk_id": "mcp_chunk_1"})
    with pytest.raises(ValueError, match="not_authorized"):
        tools.call("citation_get", {"document_id": "doc_other_profile"})
    with pytest.raises(ValueError, match="not_authorized"):
        tools.call("citation_get", {"chunk_id": "mcp_chunk_1"})


def test_replaced_file_does_not_expose_previous_text(literature):
    rt, record, _ = literature
    record = record | {"attachment_key": "NEW00001"}
    rt.registry.reconcile([record])
    result = ResearchTools(rt).call("library_search", {"query": "ocean"})
    assert not result["fulltext_hits"]
    assert result["coverage"]["text_pending"] == 1


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("run_command", {}),
        ("library_list", {"limit": 1000000}),
        ("library_list", {"limit": True}),
        ("library_search", {"query": "  "}),
        ("library_search", {"query": "x", "namespace": "other-profile"}),
        ("chunk_read", {"chunk_id": "x", "offset": -1}),
        ("citation_get", {}),
        ("citation_get", {"document_id": "doc_mcp_fixture", "chunk_id": "mcp_chunk_1"}),
        ("citation_get", {"chunk_id": "mcp_chunk_1", "namespace": "other-profile"}),
    ],
)
def test_invalid_or_unbounded_tool_requests_are_rejected(literature, name, arguments):
    with pytest.raises(ValueError):
        ResearchTools(literature[0]).call(name, arguments)


def test_http_authentication_origin_and_tool_contract(literature):
    rt, _, _ = literature
    token = "synthetic-pairing-token"
    app = create_app(token, runtime_factory=lambda *_: rt)
    base = "/v1/mcp-test-profile/tools"
    with TestClient(app) as client:
        assert client.get(base).status_code == 401
        headers = {"Authorization": "Bearer " + token}
        assert (
            client.get(
                base, headers=headers | {"Origin": "https://example.invalid"}
            ).status_code
            == 403
        )
        catalog = client.get(base, headers=headers)
        assert catalog.status_code == 200
        assert len(catalog.json()["tools"]) == 6
        assert all(t["annotations"]["readOnlyHint"] for t in catalog.json()["tools"])
        response = client.post(
            base + "/library_search", json={"query": "ocean"}, headers=headers
        )
        assert response.json()["fulltext_hits"][0]["pages"] == [2]
        assert (
            client.post(
                base + "/library_search",
                json={"query": "x", "api_key": "do-not-reflect-this"},
                headers=headers,
            ).status_code
            == 422
        )
        invalid = client.post(
            base + "/library_search", content="{broken", headers=headers
        )
        assert invalid.status_code == 422
        assert "broken" not in invalid.text
        assert (
            client.post(
                base + "/library_list", json={"x": "a" * 17000}, headers=headers
            ).status_code
            == 413
        )
        assert (
            client.post(base + "/start_agent", json={}, headers=headers).status_code
            == 422
        )
