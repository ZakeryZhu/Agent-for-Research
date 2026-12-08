"""Point reads keep live authorization without scanning every unrelated source."""

from zotero_research.scopes import ScopedRAG, ScopedMetadata


def fixture(count=79):
    sources = {
        f"doc_{i:016x}": [
            dict(
                source_id=str(i),
                document_id=f"doc_{i:016x}",
                metadata={"title": str(i)},
                path="D:/fixture.pdf",
                attachment_key=str(i),
                text_ready=True,
            )
        ]
        for i in range(count)
    }
    calls = []
    revoked = set()

    class Registry:
        def visible(self, row, selection):
            calls.append(row["source_id"])
            return row["source_id"] not in revoked

    class Metadata:
        path = None

        def get_chunk(self, key):
            doc = key.split("_chunk_")[0]
            return dict(
                chunk_id=key,
                document_id=doc,
                document_name="Fixture",
                text="evidence",
                normalized_text="evidence",
            )

        def get_document_chunks(self, key):
            return [self.get_chunk(key + "_chunk_0001")]

    rag = ScopedRAG.__new__(ScopedRAG)
    rag.registry = Registry()
    rag.historical = False
    rag.snapshot = {"selection": {"mode": "all"}, "attachments": []}
    rag.aliases = {}
    rag.failed_reads = set()
    rag.quick = None
    rag.on_change = None
    rag.metadata = ScopedMetadata(Metadata(), sources, rag.visible)
    return rag, calls, revoked


def test_one_chunk_does_not_recheck_unrelated_documents_and_revocation_is_immediate():
    rag, calls, revoked = fixture()
    key = "doc_0000000000000001_chunk_0001"
    assert rag.get_chunk(key)
    assert calls == ["1", "1"]
    calls.clear()
    revoked.add("1")
    assert rag.get_chunk(key) is None
    assert calls == ["1"]
    calls.clear()
    revoked.clear()
    assert rag.get_chunk(key) and calls == ["1", "1"]


def test_document_reads_and_pending_text_preserve_channel_semantics():
    rag, calls, _ = fixture()
    doc = "doc_0000000000000001"
    assert len(rag.get_document_chunks(doc)) == 1
    assert set(calls) == {"1"} and len(calls) <= 3
    calls.clear()
    rag.metadata.sources[doc][0]["text_ready"] = False
    assert rag.get_chunk(doc + "_chunk_0001") is None
    assert set(calls) == {"1"}


def test_duplicate_attachments_match_original_channel_membership():
    rag, calls, revoked = fixture()
    doc = "doc_0000000000000001"
    original = rag.metadata.sources[doc][0]
    rag.metadata.sources[doc].append(
        original | {"source_id": "second", "text_ready": True}
    )
    revoked.add("1")
    assert rag.channel_ready(doc, "text") == (doc in rag.channel_ids("text"))
    assert rag.get_chunk(doc + "_chunk_0001")
    revoked.add("second")
    assert (
        not rag.channel_ready(doc, "text")
        and rag.get_chunk(doc + "_chunk_0001") is None
    )
