"""Publish parsed text without depending on indexing workers or stages."""


def store_text(rag, rows, tables=(), images=()):
    first = rows[0]
    doc = {
        k: first[k]
        for k in (
            "document_id",
            "source_sha256",
            "source_path",
            "document_name",
            "chunking_version",
        )
    }
    doc.update(
        normalization_version="safe-normalization-v1",
        embedding_model=rag.config.embedding_model,
        ingestion_fingerprint=rag._fingerprint(rows),
    )
    if not rag.metadata.get_document(doc["document_id"]):
        rag.metadata.replace_document(doc, rows, list(tables), list(images))
