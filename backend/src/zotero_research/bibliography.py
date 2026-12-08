"""Local, content-versioned citation metadata; originals and task scopes stay intact."""

import hashlib
import json
import logging
import re
import threading
import unicodedata
from pathlib import Path

from thesis_research.bibliography import (
    VERSION,
    clean_title,
    extract_frontmatter,
    _title_key,
)

log = logging.getLogger(__name__)


class BibliographyResolver:
    def __init__(self, registry):
        self.registry = registry
        self.lock = threading.RLock()
        with registry.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS citation_metadata(
                digest TEXT, hint TEXT, version INTEGER, input_hash TEXT, payload TEXT,
                PRIMARY KEY(digest,hint,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS citation_identity_cache(
                identity TEXT, version INTEGER, payload TEXT,
                PRIMARY KEY(identity,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS citation_verified_records(
                digest TEXT NOT NULL, record_id TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(digest,record_id))""")

    def record_verified_metadata(self, source, fields, *, url, quote, kind):
        """Persist an externally checked catalogue record, tied to this PDF.

        This explicit ingestion boundary is for verified publisher/institution
        records, never model prose or search snippets. Rendering stays offline.
        A different file, similar title or conflicting year cannot inherit it.
        """
        from urllib.parse import urlsplit

        if kind not in {
            "publisher_record",
            "institutional_record",
            "repository_record",
        }:
            raise ValueError("Unsupported bibliography evidence kind")
        digest = source.get("sha256", "")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("A content digest is required")
        if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
            raise ValueError("An HTTPS evidence URL is required")
        allowed = {
            "title",
            "authors",
            "year",
            "venue",
            "publisher",
            "volume",
            "issue",
            "pages",
            "doi",
        }
        if set(fields) - allowed or not fields.get("title") or not fields.get("year"):
            raise ValueError("A title and publication year are required")
        fields = dict(fields, year=str(fields["year"]))
        if not re.fullmatch(r"(?:18|19|20)\d{2}", fields["year"]):
            raise ValueError("Ambiguous publication year")
        title_key = _title_key(fields["title"])
        original = source.get("metadata") or {}
        pages = self._pages(source)
        local_title = _title_key(clean_title(original.get("title"), attachment=True))
        if len(title_key) < 8 or not (
            title_key == local_title
            or any(title_key in _title_key(p["text"]) for p in pages[:4])
        ):
            raise ValueError("The record title does not identify this document")
        if title_key not in _title_key(quote) or not re.search(
            r"(?<!\d)" + fields["year"] + r"(?!\d)", quote
        ):
            raise ValueError(
                "Evidence must contain this title and its publication year"
            )
        if fields.get("authors") and (
            not isinstance(fields["authors"], list)
            or not all(
                isinstance(name, str)
                and name.strip()
                and _title_key(name) in _title_key(quote)
                for name in fields["authors"]
            )
        ):
            raise ValueError("Author attribution requires explicit record evidence")
        payload = dict(fields=fields, url=url, quote=quote, kind=kind)
        record_id = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        with self.lock, self.registry.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO citation_verified_records VALUES(?,?,?)",
                (digest, record_id, json.dumps(payload, ensure_ascii=False)),
            )
            # A newly verified field must invalidate a formerly incomplete
            # identity aggregate. It never changes raw task/Zotero records.
            db.execute(
                "DELETE FROM citation_identity_cache WHERE identity=?",
                ("file:" + digest,),
            )
        return record_id

    def _verified_records(self, source, result):
        with self.registry.connect() as db:
            records = [
                json.loads(r["payload"])
                for r in db.execute(
                    "SELECT payload FROM citation_verified_records WHERE digest=? ORDER BY record_id",
                    (source.get("sha256"),),
                )
            ]
        if not records:
            return result
        provenance = result.setdefault(
            "bibliography_provenance", {"fields": {}, "evidence": {}, "conflicts": {}}
        )
        conflicts = set(result.get("bibliography_conflicts", []))
        for field in (
            "authors",
            "year",
            "title",
            "venue",
            "publisher",
            "volume",
            "issue",
            "pages",
            "doi",
        ):
            candidates = [r for r in records if r["fields"].get(field)]
            if not candidates:
                continue
            values = {
                json.dumps(r["fields"][field], ensure_ascii=False, sort_keys=True)
                for r in candidates
            }
            if field == "year" and result.get(field):
                values.add(json.dumps(str(result[field])))
            if len(values) > 1:
                conflicts.add(field)
                result[field] = ""
                continue
            if not result.get(field) or (
                field == "title"
                and (source.get("metadata") or {}).get("itemType") == "attachment"
            ):
                result[field] = candidates[0]["fields"][field]
            if result.get(field) == candidates[0]["fields"][field]:
                provenance.setdefault("fields", {})[field] = result[field]
                provenance.setdefault("evidence", {})[field] = [
                    dict(
                        value=r["fields"][field],
                        url=r["url"],
                        text=r["quote"],
                        kind=r["kind"],
                        method="verified_catalogue",
                    )
                    for r in candidates
                ]
        if conflicts:
            result["bibliography_conflicts"] = sorted(conflicts)
        return result

    def _identity(self, source, metadata):
        """Match actual publications, never merely similar titles or author names."""
        doi = str(metadata.get("doi") or metadata.get("DOI") or "").strip().lower()
        doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi)
        if re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            return "doi:" + doi

        def normalized(text):
            return "".join(
                c
                for c in unicodedata.normalize("NFKC", text).casefold()
                if not c.isspace() and not unicodedata.category(c).startswith("P")
            )

        title = normalized(metadata.get("title") or "")
        pages = self._pages(source)
        # A repository cover can precede an otherwise identical article. Match
        # its title-bearing body page AND the next substantial page, retaining
        # every attachment/chunk locator. Shared boilerplate is insufficient.
        for first, second in zip(pages, pages[1:]):
            a, b = normalized(first["text"]), normalized(second["text"])
            if (
                len(title) >= 4
                and title in a
                and len(a) >= 1000
                and len(b) >= 700
                and second["page"] == first["page"] + 1
                and not re.search(r"copyright|allrightsreserved|目录|目錄", a[:120])
            ):
                return "body:" + hashlib.sha256((a + "\n" + b).encode()).hexdigest()
        return "file:" + source["sha256"] if source.get("sha256") else ""

    def resolve_many(self, sources):
        """Resolve cited records together and reuse verified identities on follow-up.

        Only missing fields are filled. Conflicting dates remain explicitly
        unresolved rather than selecting whichever record happened to come first.
        No Zotero records or immutable task snapshots are rewritten.
        """
        result, groups = {}, {}
        for source in sources:
            meta = self.resolve(source)
            years = set(
                re.findall(
                    r"(?<!\d)(?:18|19|20)\d{2}(?!\d)", str(meta.get("year") or "")
                )
            )
            if len(years) == 1:
                meta["year"] = next(iter(years))
            elif len(years) > 1:
                meta["year"] = ""
                meta["bibliography_conflicts"] = ["year"]
            evidence = meta.get("bibliography_provenance", {}).get("evidence", {})
            original = source.get("metadata") or {}
            meta["bibliography_verified_fields"] = [
                field
                for field in ("authors", "year")
                if meta.get(field) and (evidence.get(field) or original.get(field))
            ]
            identity = self._identity(source, meta)
            if identity:
                meta["bibliography_identity"] = identity
                groups.setdefault(identity, []).append(meta)
            result[source["document_id"]] = meta
        fields = (
            "authors",
            "year",
            "venue",
            "publicationTitle",
            "publisher",
            "place",
            "volume",
            "issue",
        )
        with self.lock, self.registry.connect() as db:
            for identity, group in groups.items():
                row = db.execute(
                    "SELECT payload FROM citation_identity_cache WHERE identity=? AND version=?",
                    (identity, VERSION),
                ).fetchone()
                saved = json.loads(row["payload"]) if row else {}
                combined = dict(saved)
                aliases = set(saved.get("bibliography_author_aliases", []))
                for meta in group:
                    authors = meta.get("authors") or []
                    for author in authors if isinstance(authors, list) else [authors]:
                        if isinstance(author, str):
                            aliases.add(author)
                        elif isinstance(author, dict):
                            aliases.add(
                                author.get("name")
                                or " ".join(
                                    filter(
                                        None,
                                        (
                                            author.get("firstName"),
                                            author.get("lastName"),
                                        ),
                                    )
                                )
                            )
                # Freeze a confirmed publication's preferred attribution across
                # narrowed scopes, while keeping alternative scripts/transliterations.
                if not combined.get("authors"):
                    candidates = [m["authors"] for m in group if m.get("authors")]
                    if candidates:
                        combined["authors"] = min(
                            candidates,
                            key=lambda a: (
                                not bool(re.search(r"[\u3400-\u9fff]", str(a))),
                                json.dumps(a, ensure_ascii=False),
                            ),
                        )
                verified = set(saved.get("bibliography_verified_fields", []))
                for meta in group:
                    verified.update(meta.get("bibliography_verified_fields", []))
                conflicts = set(saved.get("conflicts", []))
                for meta in group:
                    conflicts.update(meta.get("bibliography_conflicts", []))
                years = {str(m["year"]) for m in [saved, *group] if m.get("year")}
                if len(years) > 1:
                    conflicts.add("year")
                for field in fields:
                    if field in conflicts:
                        combined.pop(field, None)
                        continue
                    if not combined.get(field):
                        combined[field] = next(
                            (m[field] for m in group if m.get(field)), ""
                        )
                combined["conflicts"] = sorted(conflicts)
                combined["bibliography_verified_fields"] = sorted(verified - conflicts)
                combined["bibliography_author_aliases"] = sorted(aliases - {""})
                db.execute(
                    "INSERT OR REPLACE INTO citation_identity_cache VALUES(?,?,?)",
                    (identity, VERSION, json.dumps(combined, ensure_ascii=False)),
                )
                for meta in group:
                    for field in fields:
                        if field in conflicts:
                            meta[field] = ""
                        elif (
                            not meta.get(field) or field == "authors"
                        ) and combined.get(field):
                            meta[field] = combined[field]
                    if conflicts:
                        meta["bibliography_conflicts"] = sorted(conflicts)
                    meta["bibliography_verified_fields"] = combined[
                        "bibliography_verified_fields"
                    ]
                    meta["bibliography_author_aliases"] = combined[
                        "bibliography_author_aliases"
                    ]
        return result

    def _pages(self, source) -> list[dict]:
        digest = source.get("sha256")
        if not digest:
            return []
        config = source.get("parser_version")
        if not config:
            from .pdf_pages import VERSION as page_version

            config = page_version
        # Reuse committed physical page text/OCR, not semantic chunks or search hits.
        with self.registry.connect() as db:
            rows = db.execute(
                """SELECT page,kind,native,ocr FROM pdf_pages
                WHERE digest=? AND config=? AND (page<=8 OR page>(
                    SELECT MAX(page)-3 FROM pdf_pages WHERE digest=? AND config=?)) ORDER BY page""",
                (digest, config, digest, config),
            ).fetchall()
        return [
            dict(
                page=r["page"],
                text="\n".join(
                    t
                    for t in (r["native"] if r["kind"] != "damaged" else "", r["ocr"])
                    if t
                ),
                method="native_and_ocr" if r["ocr"] else "native",
            )
            for r in rows
        ]

    def resolve_citations(self, sources, refs, metadata=None):
        """Return per-Chunk attribution; a PDF can contain multiple papers."""
        from thesis_research.publication_parts import issue_articles

        sources = {s["document_id"]: s for s in sources}
        metadata = (
            metadata
            if metadata is not None
            else self.resolve_many(list(sources.values()))
        )
        parts, result = {}, {}
        for ref in refs:
            cid = ref.get("chunk_id", "")
            did = cid.rsplit("_chunk_", 1)[0]
            meta, source = dict(metadata.get(did, {})), sources.get(did)
            if not source:
                continue
            if not meta.get("authors") and ref.get("pages"):
                if did not in parts:
                    from .pdf_pages import VERSION as page_version

                    with self.registry.connect() as db:
                        rows = db.execute(
                            "SELECT page,kind,native,ocr FROM pdf_pages WHERE digest=? AND config=? ORDER BY page",
                            (
                                source.get("sha256"),
                                source.get("parser_version") or page_version,
                            ),
                        ).fetchall()
                    pages = [
                        dict(
                            page=r["page"],
                            text="\n".join(
                                t
                                for t in (
                                    r["native"] if r["kind"] != "damaged" else "",
                                    r["ocr"],
                                )
                                if t
                            ),
                        )
                        for r in rows
                    ]
                    parts[did] = issue_articles(pages)
                cited_pages = [p for p in ref["pages"] if isinstance(p, int) and p > 0]
                matches = [
                    p
                    for p in parts[did]
                    if cited_pages
                    and all(
                        p["physical_start"] <= n <= p["physical_end"]
                        for n in cited_pages
                    )
                ]
                if len(matches) == 1:
                    part = matches[0]
                    meta.update(
                        {key: part[key] for key in ("title", "authors", "year")}
                    )
                    meta.update(
                        bibliography_identity="article:"
                        + source["sha256"]
                        + ":"
                        + str(part["physical_start"]),
                        bibliography_part={
                            "physical_start": part["physical_start"],
                            "physical_end": part["physical_end"],
                        },
                        bibliography_verified_fields=["title", "authors", "year"],
                        DOI="",
                        doi="",
                        bibliography_conflicts=[],
                        bibliography_provenance={
                            "fields": {
                                k: part[k] for k in ("title", "authors", "year")
                            },
                            "evidence": {
                                k: [
                                    dict(
                                        kind="issue_contents_and_title_page",
                                        **part["evidence"],
                                    )
                                ]
                                for k in ("title", "authors", "year")
                            },
                        },
                    )
            result[cid] = meta
        return result

    def _native_pages(self, source):
        """Only a current, hash-matching file may supply new fallback metadata."""
        if not self.registry.current(source):
            return []
        path = Path(source.get("path") or "")
        if not path.is_file():
            return []
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != source.get(
                "sha256"
            ):
                return []
        import pypdfium2 as pdfium
        from docling.utils.locks import pypdfium2_lock

        result = []
        with pypdfium2_lock, pdfium.PdfDocument(str(path)) as doc:
            for i in sorted(
                set(range(min(8, len(doc))))
                | set(range(max(0, len(doc) - 3), len(doc)))
            ):
                page = doc[i]
                try:
                    textpage = page.get_textpage()
                    try:
                        text = textpage.get_text_bounded() or ""
                    finally:
                        textpage.close()
                finally:
                    page.close()
                result.append(dict(page=i + 1, text=text, method="native"))
        return result

    def resolve(self, source):
        original = source.get("metadata") or {}
        result = dict(original)
        title = clean_title(
            original.get("title"),
            attachment=original.get("itemType") == "attachment",
            authors=original.get("authors", []),
        )
        result["title"] = title
        # A filename's author suffix is only a search hint until PDF evidence
        # confirms the author. It is never copied into the author field.
        hint = title
        if original.get("itemType") == "attachment":
            hint = re.sub(
                r"\s*[（(](?:\[[^\]]{1,4}\]\s*)?[\u3400-\u9fff·\s]{2,18}[）)]$",
                "",
                title,
            )
        if original.get("authors") and re.search(
            r"(?<!\d)(?:18|19|20)\d{2}(?!\d)", str(original.get("year") or "")
        ):
            return self._verified_records(source, result)
        digest = source.get("sha256")
        if not digest:
            return result
        try:
            with self.lock:
                pages = self._pages(source)
                signature = hashlib.sha256(
                    json.dumps(pages, ensure_ascii=False, sort_keys=True).encode()
                ).hexdigest()
                with self.registry.connect() as db:
                    cached = db.execute(
                        "SELECT input_hash,payload FROM citation_metadata WHERE digest=? AND hint=? AND version=?",
                        (digest, hint, VERSION),
                    ).fetchone()
                if cached and cached["input_hash"] == signature:
                    extracted = json.loads(cached["payload"])
                else:
                    if not pages:
                        pages = self._native_pages(source)
                    extracted = extract_frontmatter(pages, hint)
                    # No available page text is not a permanent negative result.
                    if pages:
                        with self.registry.connect() as db:
                            db.execute(
                                "INSERT OR REPLACE INTO citation_metadata VALUES(?,?,?,?,?)",
                                (
                                    digest,
                                    hint,
                                    VERSION,
                                    signature,
                                    json.dumps(extracted, ensure_ascii=False),
                                ),
                            )
            for key, value in extracted["fields"].items():
                if not original.get(key):
                    result[key] = value
            if original.get("itemType") == "attachment":
                result["title"] = extracted["fields"].get("title") or clean_title(
                    original.get("title"),
                    attachment=True,
                    authors=result.get("authors", []),
                )
            result["bibliography_provenance"] = dict(digest=digest, **extracted)
        except Exception as exc:
            # Optional bibliography enrichment must not make a saved answer unreadable.
            log.warning(
                "Citation metadata extraction unavailable (%s)", type(exc).__name__
            )
        return self._verified_records(source, result)
