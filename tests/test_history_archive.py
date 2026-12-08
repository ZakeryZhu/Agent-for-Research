import sqlite3
from types import SimpleNamespace
import pytest
from thesis_rag.config import RAGConfig
from thesis_rag.metadata import MetadataStore
from zotero_research.history_archive import archived_rag


def test_history_uses_frozen_evidence_without_overwriting_new_index(tmp_path):
    archive = tmp_path / "history-archives" / "restored-1"
    current = tmp_path / "corpus"
    for directory, text in [
        (archive, "Original evidence"),
        (current, "Reparsed different evidence"),
    ]:
        store = MetadataStore(directory / "metadata.sqlite3")
        with store.connect() as db:
            db.execute("CREATE TABLE receipt_fixture (id TEXT PRIMARY KEY, text TEXT)")
            db.execute("INSERT INTO receipt_fixture VALUES (?,?)", ("same-chunk", text))
    base = SimpleNamespace(
        config=RAGConfig(
            data_dir=current,
            sqlite_path=current / "metadata.sqlite3",
            chroma_path=current / "chroma",
            processed_dir=current / "processed",
            collection_name="fixture",
            embedding_model="",
            api_base="",
            api_key=None,
        ),
        metadata=MetadataStore(current / "metadata.sqlite3"),
    )
    restored = archived_rag(base, tmp_path, {"_restored_corpus": "restored-1"})
    with restored.metadata.connect() as db:
        assert (
            db.execute("SELECT text FROM receipt_fixture").fetchone()[0]
            == "Original evidence"
        )
        with pytest.raises(sqlite3.OperationalError):
            db.execute("DELETE FROM receipt_fixture")
    with base.metadata.connect() as db:
        assert (
            db.execute("SELECT text FROM receipt_fixture").fetchone()[0]
            == "Reparsed different evidence"
        )
    assert archived_rag(base, tmp_path, {}) is base
    for name in ("../../outside", "missing"):
        with pytest.raises(ValueError):
            archived_rag(base, tmp_path, {"_restored_corpus": name})
