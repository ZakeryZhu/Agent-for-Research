from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .models import Chunk, ParsedElement, SourceFragment
from .sentence_splitter import BilingualSentenceSplitter
from .tokenization import ReproducibleTokenizer


CHUNKING_VERSION = "paragraph-first-v1"


class ParagraphFirstChunker:
    def __init__(self, max_tokens: int = 500) -> None:
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        self.max_tokens = max_tokens
        self.tokenizer = ReproducibleTokenizer()
        self.sentences = BilingualSentenceSplitter()

    def chunk(
        self,
        elements: Iterable[ParsedElement],
        *,
        document_id: str,
        document_name: str,
        source_path: str,
        source_sha256: str,
    ) -> list[Chunk]:
        chunks: list[Chunk] = []
        current: list[SourceFragment] = []
        current_family: str | None = None
        current_heading: list[str] = []

        def flush() -> None:
            nonlocal current, current_family, current_heading
            if not current:
                return
            chunks.append(
                self._build_chunk(
                    current,
                    len(chunks),
                    document_id,
                    document_name,
                    source_path,
                    source_sha256,
                )
            )
            current = []
            current_family = None
            current_heading = []

        for element in elements:
            if element.excluded_from_chunking or not element.text:
                continue
            if element.family in {"table", "picture"}:
                flush()
                current = self._split_element(element)
                flush()
                continue
            fragments = self._split_element(element)
            groups: list[list[SourceFragment]] = []
            for fragment in fragments:
                if groups and groups[-1][0].split_group == fragment.split_group:
                    groups[-1].append(fragment)
                else:
                    groups.append([fragment])
            for group in groups:
                candidate = current + group
                same_context = not current or (
                    current_family == element.family
                    and current_heading == element.heading_path
                )
                if current and (
                    not same_context
                    or self.tokenizer.count(self._compose_content(candidate))
                    > self.max_tokens
                ):
                    flush()
                current.extend(group)
                current_family = element.family
                current_heading = list(element.heading_path)
                if (
                    self.tokenizer.count(self._compose_content(current))
                    > self.max_tokens
                ):
                    flush()
        flush()

        for index, chunk in enumerate(chunks):
            chunk.prev_chunk_id = chunks[index - 1].chunk_id if index else None
            chunk.next_chunk_id = (
                chunks[index + 1].chunk_id if index + 1 < len(chunks) else None
            )
        return chunks

    def _split_element(self, element: ParsedElement) -> list[SourceFragment]:
        components = element.source_components or [
            {
                "source_element_id": element.element_id,
                "element_index": element.element_index,
                "element_type": element.element_type,
                "text": element.text,
                "raw_text": element.raw_text or element.text,
                "normalized_text": element.normalized_text or element.text,
                "alignment": [[i, i + 1] for i in range(len(element.text))],
                "normalization_changes": list(element.normalization_changes),
                "quality_flags": list(element.quality_flags),
                "pages": list(element.pages),
                "bboxes": list(element.bboxes),
                "docling_ref": element.docling_ref,
            }
        ]
        if (
            element.family in {"table", "picture"}
            or self.tokenizer.count(element.text) <= self.max_tokens
        ):
            return self._map_parts_to_components(
                element, components, [element.text], sentence_split=False
            )

        sentences = self.sentences.split(element.text)
        packed: list[str] = []
        buffer = ""
        for sentence in sentences:
            candidate = buffer + sentence
            if buffer and self.tokenizer.count(candidate) > self.max_tokens:
                packed.append(buffer)
                buffer = sentence
            else:
                buffer = candidate
        if buffer:
            packed.append(buffer)
        if "".join(packed) != element.text:
            raise ValueError(f"Split lost text for {element.element_id}")
        return self._map_parts_to_components(
            element, components, packed, sentence_split=True
        )

    @staticmethod
    def _map_parts_to_components(
        element: ParsedElement,
        components: list[dict[str, Any]],
        parts: list[str],
        *,
        sentence_split: bool,
    ) -> list[SourceFragment]:
        component_ranges: list[tuple[int, int, dict[str, Any]]] = []
        cursor = 0
        for component in components:
            text = str(component.get("normalized_text", component["text"]))
            component_ranges.append((cursor, cursor + len(text), component))
            cursor += len(text)
        if cursor != len(element.text):
            raise ValueError(f"Component text mismatch for {element.element_id}")

        fragments: list[SourceFragment] = []
        part_start = 0
        for part_index, part in enumerate(parts):
            part_end = part_start + len(part)
            for component_start, component_end, component in component_ranges:
                overlap_start = max(part_start, component_start)
                overlap_end = min(part_end, component_end)
                if overlap_start >= overlap_end:
                    continue
                local_start = overlap_start - component_start
                local_end = overlap_end - component_start
                component_text = str(
                    component.get("normalized_text", component["text"])
                )
                raw_component_text = str(component.get("raw_text", component_text))
                alignment = list(component.get("alignment", []))
                if not alignment:
                    alignment = [[i, i + 1] for i in range(len(component_text))]
                raw_start = int(alignment[local_start][0])
                raw_end = int(alignment[local_end - 1][1])
                normalized_slice = component_text[local_start:local_end]
                raw_slice = raw_component_text[raw_start:raw_end]
                pages = list(component.get("pages", []))
                ref = component.get("docling_ref")
                source_id = str(component["source_element_id"])
                fragments.append(
                    SourceFragment(
                        element_id=element.element_id,
                        element_index=element.element_index,
                        element_type=str(
                            component.get("element_type", element.element_type)
                        ),
                        text=normalized_slice,
                        raw_text=raw_slice,
                        normalized_text=normalized_slice,
                        page_start=min(pages) if pages else None,
                        page_end=max(pages) if pages else None,
                        pages=pages,
                        bboxes=list(component.get("bboxes", [])),
                        heading_path=list(element.heading_path),
                        docling_ref=str(ref) if ref is not None else None,
                        source_element_ids=[source_id],
                        docling_refs=[str(ref)] if ref is not None else [],
                        normalization_changes=[
                            item
                            for item in component.get("normalization_changes", [])
                            if int(item.get("normalized_start", 0)) <= local_end
                            and int(item.get("normalized_end", 0)) >= local_start
                        ],
                        quality_flags=list(component.get("quality_flags", [])),
                        raw_span=[raw_start, raw_end],
                        normalized_span=[local_start, local_end],
                        sentence_split=sentence_split,
                        split_group=part_index,
                    )
                )
            part_start = part_end
        if part_start != len(element.text):
            raise ValueError(f"Part text mismatch for {element.element_id}")
        if "".join(fragment.text for fragment in fragments) != element.text:
            raise ValueError(f"Provenance mapping lost text for {element.element_id}")
        return fragments

    def _build_chunk(
        self,
        fragments: list[SourceFragment],
        index: int,
        document_id: str,
        document_name: str,
        source_path: str,
        source_sha256: str,
    ) -> Chunk:
        content = self._compose_content(fragments)
        raw_text = self._compose_field(fragments, "raw_text")
        token_count = self.tokenizer.count(content)
        pages = sorted({page for item in fragments for page in item.pages})
        anomalies: list[str] = []
        if token_count > self.max_tokens:
            anomalies.append("over_token_limit_unsplittable_sentence")
        if not pages:
            anomalies.append("page_unknown")
        quality_flags = [
            flag for fragment in fragments for flag in fragment.quality_flags
        ]
        structural_only = all(
            item.element_type in {"section_header", "title", "caption", "footnote"}
            for item in fragments
        )
        if token_count < 50 and not structural_only:
            quality_flags.append(
                {
                    "code": "suspected_abnormally_short_chunk",
                    "status": "review",
                    "token_count": token_count,
                    "reason": "非纯标题/表题/脚注 Chunk 少于 50 Token",
                }
            )
        element_types = list(dict.fromkeys(item.element_type for item in fragments))
        element_ids = list(
            dict.fromkeys(
                source_id
                for item in fragments
                for source_id in (item.source_element_ids or [item.element_id])
            )
        )
        bboxes = [bbox for item in fragments for bbox in item.bboxes]
        return Chunk(
            chunk_id=f"{document_id}_chunk_{index:04d}",
            document_id=document_id,
            document_name=document_name,
            source_path=source_path,
            source_sha256=source_sha256,
            chunk_index=index,
            content=content,
            raw_text=raw_text,
            normalized_text=content,
            token_count=token_count,
            page_start=min(pages) if pages else None,
            page_end=max(pages) if pages else None,
            pages=pages,
            prev_chunk_id=None,
            next_chunk_id=None,
            element_types=element_types,
            element_ids=element_ids,
            heading_path=list(fragments[-1].heading_path),
            bboxes=bboxes,
            source_fragments=list(fragments),
            anomalies=anomalies,
            quality_flags=quality_flags,
            tokenizer=self.tokenizer.identifier,
            tokenizer_version=self.tokenizer.package_version,
            chunking_version=CHUNKING_VERSION,
        )

    @staticmethod
    def _compose_content(fragments: list[SourceFragment]) -> str:
        return ParagraphFirstChunker._compose_field(fragments, "text")

    @staticmethod
    def _compose_field(fragments: list[SourceFragment], field_name: str) -> str:
        result = ""
        previous_id: str | None = None
        for item in fragments:
            if result and previous_id != item.element_id:
                result += "\n\n"
            result += str(getattr(item, field_name))
            previous_id = item.element_id
        return result

    @staticmethod
    def validate_integrity(
        elements: Iterable[ParsedElement], chunks: Iterable[Chunk]
    ) -> dict[str, object]:
        expected_normalized = {
            item.element_id: item.normalized_text or item.text
            for item in elements
            if not item.excluded_from_chunking and item.text
        }
        expected_raw = {
            item.element_id: item.raw_text or item.text
            for item in elements
            if not item.excluded_from_chunking and item.text
        }
        actual_normalized: dict[str, list[str]] = defaultdict(list)
        actual_raw: dict[str, list[str]] = defaultdict(list)
        for chunk in chunks:
            for fragment in chunk.source_fragments:
                actual_normalized[fragment.element_id].append(fragment.normalized_text)
                actual_raw[fragment.element_id].append(fragment.raw_text)
        normalized_mismatches = [
            element_id
            for element_id, text in expected_normalized.items()
            if "".join(actual_normalized.get(element_id, [])) != text
        ]
        raw_mismatches = [
            element_id
            for element_id, text in expected_raw.items()
            if "".join(actual_raw.get(element_id, [])) != text
        ]
        unexpected = sorted(set(actual_normalized) - set(expected_normalized))
        return {
            "passed": not normalized_mismatches
            and not raw_mismatches
            and not unexpected,
            "checked_elements": len(expected_normalized),
            "normalized_text_passed": not normalized_mismatches,
            "raw_text_passed": not raw_mismatches,
            "mismatched_element_ids": normalized_mismatches,
            "raw_mismatched_element_ids": raw_mismatches,
            "unexpected_element_ids": unexpected,
        }
