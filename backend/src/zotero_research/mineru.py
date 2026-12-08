"""MinerU's documented cloud task API; only explicitly selected pages leave the PC."""

import hashlib
import io
import json
import time
import zipfile
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from .paths import atomic_json
from .pdf_job import PdfPaused

BASE = "https://mineru.net/api/v4"
MAX_RESULT = 100 * 1024 * 1024


class MinerUError(ValueError):
    pass


def split_pdf(path, numbers, target):
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import DependencyError

    try:
        with Path(path).open("rb") as stream:
            reader = PdfReader(stream, strict=False)
            writer = PdfWriter()
            for n in numbers:
                if type(n) is not int or not 1 <= n <= len(reader.pages):
                    raise ValueError("待处理物理页码无效")
                writer.add_page(reader.pages[n - 1])
            writer.write(target)
    except DependencyError:
        raise MinerUError(
            "PDF 页面拆分缺少 AES 加密支持组件（cryptography）；请更新本地运行组件。"
        ) from None


class _TableText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cell = None
        self.cells = []
        self.row = -1
        self.column = 0
        self.occupied = set()

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row += 1
            self.column = 0
        if tag in ("td", "th"):
            self.cell = []
            self.tag = tag
            attrs = dict(attrs)
            try:
                self.rowspan = max(1, int(attrs.get("rowspan") or "1"))
                self.colspan = max(1, int(attrs.get("colspan") or "1"))
            except ValueError:
                raise MinerUError("MinerU 表格合并单元格信息无效") from None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            row = max(0, self.row)
            while (row, self.column) in self.occupied:
                self.column += 1
            end_row = row + self.rowspan
            end_col = self.column + self.colspan
            if (
                end_row > 5000
                or end_col > 256
                or self.rowspan * self.colspan + len(self.occupied) > 100000
            ):
                raise MinerUError("MinerU 表格尺寸超出处理范围")
            text = " ".join(self.cell).strip()
            self.cells.append(
                {
                    "text": text,
                    "start_row_offset_idx": row,
                    "end_row_offset_idx": end_row,
                    "start_col_offset_idx": self.column,
                    "end_col_offset_idx": end_col,
                    "row_span": self.rowspan,
                    "col_span": self.colspan,
                    "column_header": self.tag == "th",
                }
            )
            self.occupied.update(
                (r, c) for r in range(row, end_row) for c in range(self.column, end_col)
            )
            self.column = end_col
            self.cell = None

    def structure(self):
        return {
            "num_rows": max((c["end_row_offset_idx"] for c in self.cells), default=0),
            "num_cols": max((c["end_col_offset_idx"] for c in self.cells), default=0),
            "table_cells": self.cells,
        }

    def markdown(self):
        if not self.cells:
            return ""
        shape = self.structure()
        width = shape["num_cols"]
        if width * shape["num_rows"] > 100000:
            raise MinerUError("MinerU 表格尺寸超出处理范围")
        rows = [[""] * width for _ in range(shape["num_rows"])]
        for c in self.cells:
            rows[c["start_row_offset_idx"]][c["start_col_offset_idx"]] = c[
                "text"
            ].replace("|", "\\|")
        lines = ["| " + " | ".join(r) + " |" for r in rows]
        lines.insert(1, "| " + " | ".join(["---"] * width) + " |")
        return "\n".join(lines)


def _text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (_text(v) for v in value)))
    if isinstance(value, dict):
        return _text(value.get("text", value.get("content", "")))
    return ""


def _table(html):
    if not isinstance(html, str):
        raise MinerUError("表格内容格式无效")
    table = _TableText()
    table.feed(html)
    table.close()
    if not table.cells:
        raise MinerUError("表格未返回可核查的单元格")
    # Validate dimensions before allocating Markdown or publishing any cells.
    table.markdown()
    return table


def _cell_counts(table):
    return Counter("".join(c["text"].split()) for c in table.cells if c["text"].strip())


def _overlap(a, b):
    """Both boxes are on the same subset page, normalized to 0..1000."""
    if not all(
        isinstance(box, list)
        and len(box) == 4
        and all(type(v) in (int, float) for v in box)
        for box in (a, b)
    ):
        return 0
    area = lambda box: max(0, box[2] - box[0]) * max(0, box[3] - box[1])
    intersection = area(
        [max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])]
    )
    union = area(a) + area(b) - intersection
    return intersection / union if union else 0


def _page_tables(archive, files, content_name, numbers):
    """Read the provider's pre-merge, page-located tables when supplied.

    The optional model output is only used after a unique geometry match. It
    does not replace prose or relax the required original-page mapping.
    """
    prefix = content_name.removesuffix("_content_list.json")
    names = [f for f in files if f.filename == prefix + "_model.json"]
    if not names:
        names = [f for f in files if f.filename.endswith("_model.json")]
    if len(names) != 1 or names[0].file_size > MAX_RESULT:
        return {}
    try:
        raw = json.loads(archive.read(names[0]))
        if not isinstance(raw, list) or len(raw) != len(numbers):
            return {}
        found = {}
        for idx, blocks in enumerate(raw):
            if not isinstance(blocks, list):
                continue
            for block in blocks:
                if not isinstance(block, dict) or block.get("type") != "table":
                    continue
                bbox = block.get("bbox")
                if (
                    not isinstance(bbox, list)
                    or len(bbox) != 4
                    or not all(type(x) in (int, float) and 0 <= x <= 1 for x in bbox)
                ):
                    continue
                html = block.get("content")
                try:
                    table = _table(html)
                except (ValueError, TypeError):
                    continue
                found.setdefault(idx, []).append(
                    {"bbox": [x * 1000 for x in bbox], "html": html, "table": table}
                )
        return found
    except (ValueError, KeyError, zipfile.BadZipFile):
        return {}


def _prepare_tables(rows, originals, numbers):
    """Isolate invalid tables and prove cross-page membership from actual cells."""
    prepared = {}
    for i, row in enumerate(rows):
        if row.get("type") != "table":
            continue
        html = row.get("table_body") or _text(row.get("text", row.get("content", "")))
        parsed = None
        error = None
        try:
            parsed = _table(html)
        except (ValueError, TypeError) as exc:
            error = str(exc)
        matches = [
            t
            for t in originals.get(row["page_idx"], [])
            if _overlap(row.get("bbox"), t["bbox"]) >= 0.85
        ]
        original = matches[0] if len(matches) == 1 else None
        selected = original["table"] if original else parsed
        selected_html = original["html"] if original else html
        prepared[i] = dict(
            row=row,
            canonical=parsed,
            original=original,
            table=selected,
            html=selected_html,
            error=error,
            pages=[numbers[row["page_idx"]]],
            members=[i],
        )

    # A continuation is never guessed just from adjacency or an empty block.
    # Its own page-located cells must occur in a larger canonical table; all
    # canonical cells must then be covered by the proven source pages.
    for head_id, head in prepared.items():
        canonical, original = head["canonical"], head["original"]
        if (
            not canonical
            or not original
            or len(canonical.cells) <= len(original["table"].cells)
        ):
            continue
        full = _cell_counts(canonical)
        own = _cell_counts(original["table"])
        if not own or not own <= full:
            continue
        members = [head_id]
        counts = own.copy()
        previous = head["row"]["page_idx"]
        for idx in range(previous + 1, len(numbers)):
            if numbers[idx] != numbers[previous] + 1:
                break
            matches = [
                (i, item)
                for i, item in prepared.items()
                if item["row"]["page_idx"] == idx
                and item["canonical"] is None
                and not item["row"].get("table_body")
                and item["original"]
                and item["original"]["table"].structure()["num_cols"]
                == canonical.structure()["num_cols"]
                and _cell_counts(item["original"]["table"])
                and _cell_counts(item["original"]["table"]) <= full
            ]
            if len(matches) != 1:
                break
            item_id, item = matches[0]
            # Two heads claiming the same continuation would make provenance ambiguous.
            if item.get("covered_by") is not None:
                break
            members.append(item_id)
            counts.update(_cell_counts(item["original"]["table"]))
            previous = idx
            if full <= counts:
                head.update(
                    table=canonical,
                    html=head["row"].get("table_body"),
                    pages=[numbers[prepared[k]["row"]["page_idx"]] for k in members],
                    members=members,
                )
                for member in members[1:]:
                    prepared[member]["covered_by"] = head_id
                break
    return prepared


def read_result(blob, numbers, output):
    """Accept page-located content only. Markdown without page provenance is insufficient."""
    output = Path(output)
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        files = archive.infolist()
        if len(files) > 10000 or sum(f.file_size for f in files) > MAX_RESULT * 3:
            raise MinerUError("MinerU 结果压缩包过大")
        candidates = [
            f
            for f in files
            if f.filename.endswith(("content_list.json", "structured_content.json"))
        ]
        if not candidates:
            raise MinerUError("MinerU 未返回带物理页码的结构化内容，已保留原正文")
        if candidates[0].file_size > MAX_RESULT:
            raise MinerUError("MinerU 结构化内容过大")
        raw = json.loads(archive.read(candidates[0]))
        if isinstance(raw, dict) and isinstance(raw.get("pages"), list):
            rows = [
                dict(b, page_idx=p["page_idx"])
                for p in raw["pages"]
                for b in p.get("blocks", [])
            ]
        elif isinstance(raw, list) and all(isinstance(r, dict) for r in raw):
            rows = raw
        else:
            raise MinerUError("MinerU 返回了不支持的结构化格式")
        for row in rows:
            idx = row.get("page_idx")
            if type(idx) is not int or not 0 <= idx < len(numbers):
                raise MinerUError("MinerU 返回的页码无法对应原 PDF，未发布本次结果")
        originals = _page_tables(archive, files, candidates[0].filename, numbers)
        prepared = _prepare_tables(rows, originals, numbers)
        result = {str(n): {"elements": [], "tables": [], "images": []} for n in numbers}
        for i, row in enumerate(rows):
            idx = row.get("page_idx")
            if type(idx) is not int or not 0 <= idx < len(numbers):
                raise MinerUError("MinerU 返回的页码无法对应原 PDF，未发布本次结果")
            page = result[str(numbers[idx])]
            kind = row.get("type", "text")
            ref = f"#/blocks/{i}"
            body = _text(row.get("text", row.get("content", "")))
            source_pages = [numbers[idx]]
            if kind == "table":
                item = prepared[i]
                if item.get("covered_by") is not None:
                    head = item["covered_by"]
                    page.setdefault("covered_by_tables", []).append(
                        {"page": prepared[head]["pages"][0], "ref": f"#/blocks/{head}"}
                    )
                    continue
                table, html = item["table"], item["html"]
                if table is None:
                    page.setdefault("warnings", []).append(
                        {
                            "code": "table_cells_unavailable",
                            "page": numbers[idx],
                            "ref": ref,
                            "message": item["error"] or "表格单元格尚未识别",
                        }
                    )
                    # Keep the original table image as evidence; never pass an
                    # unparsed table/caption off as a verified numerical table.
                    name = row.get("img_path", "")
                    asset = next(
                        (
                            f
                            for f in files
                            if name
                            and (f.filename == name or f.filename.endswith("/" + name))
                        ),
                        None,
                    )
                    if (
                        asset
                        and asset.file_size <= 20 * 1024 * 1024
                        and Path(asset.filename).suffix.lower()
                        in (".png", ".jpg", ".jpeg", ".webp")
                    ):
                        data = archive.read(asset)
                        output.mkdir(parents=True, exist_ok=True)
                        saved = output / (
                            hashlib.sha256(data).hexdigest()
                            + Path(asset.filename).suffix.lower()
                        )
                        saved.write_bytes(data)
                        page["images"].append(
                            {
                                "docling_ref": ref,
                                "caption": _text(row.get("table_caption", "")),
                                "file_path": str(saved),
                                "status": "table_structure_unavailable",
                                "bboxes": [],
                            }
                        )
                    continue
                source_pages = item["pages"]
                body = table.markdown()
                caption = _text(row.get("table_caption", ""))
                body = "\n".join(
                    filter(None, (caption, body, _text(row.get("table_footnote", ""))))
                )
                page["tables"].append(
                    {
                        "docling_ref": ref,
                        "caption": caption,
                        "pages": source_pages,
                        "markdown": body,
                        "structure": dict(
                            table.structure(), html=html, source_pages=source_pages
                        ),
                        "raw_docling": {
                            "content_blocks": [rows[m] for m in item["members"]],
                            "source_pages": source_pages,
                        },
                    }
                )
            elif kind == "image":
                caption = _text(row.get("image_caption", ""))
                body = caption
                name = row.get("img_path", "")
                asset = next(
                    (
                        f
                        for f in files
                        if name
                        and (f.filename == name or f.filename.endswith("/" + name))
                    ),
                    None,
                )
                saved = None
                if (
                    asset
                    and asset.file_size <= 20 * 1024 * 1024
                    and Path(asset.filename).suffix.lower()
                    in (".png", ".jpg", ".jpeg", ".webp")
                ):
                    image = archive.read(asset)
                    output.mkdir(parents=True, exist_ok=True)
                    saved = output / (
                        hashlib.sha256(image).hexdigest()
                        + Path(asset.filename).suffix.lower()
                    )
                    saved.write_bytes(image)
                page["images"].append(
                    {
                        "docling_ref": ref,
                        "caption": caption,
                        "bboxes": [],
                        "file_path": str(saved) if saved else None,
                        "status": "saved" if saved else "image_unavailable",
                    }
                )
            if body.strip():
                page["elements"].append(
                    {
                        "element_type": kind,
                        "family": "table"
                        if kind == "table"
                        else "picture"
                        if kind == "image"
                        else "body",
                        "text": body,
                        "docling_ref": ref,
                        "pages": source_pages,
                    }
                )
        return result


def _asset_url(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or not any(
            host == suffix or host.endswith("." + suffix)
            for suffix in (
                "mineru.net",
                "openxlab.org.cn",
                "aliyuncs.com",
                "shlab.tech",
            )
        )
    ):
        raise MinerUError("MinerU 返回的文件地址不受支持")
    return url


class MinerUClient:
    def __init__(self, key, *, client=None, cancelled=lambda: False, wait=None):
        self.key, self.cancelled = key, cancelled
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(30, connect=10), follow_redirects=False
        )
        self.owns_client = client is None
        self.wait = wait or self._wait

    def close(self):
        if self.owns_client:
            self.client.close()

    def check(self):
        if self.cancelled():
            raise PdfPaused()

    def _wait(self, seconds):
        end = time.monotonic() + seconds
        while True:
            self.check()
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.15, remaining))

    def api(self, method, endpoint, payload=None):
        self.check()
        try:
            response = self.client.request(
                method,
                BASE + endpoint,
                json=payload,
                headers={"Authorization": "Bearer " + self.key},
            )
            self.check()
            if response.status_code != 200:
                raise MinerUError(
                    f"MinerU 请求失败（HTTP {response.status_code}），请检查密钥、额度或网络"
                )
            data = response.json()
            if data.get("code") != 0 or not isinstance(data.get("data"), dict):
                raise MinerUError("MinerU 未接受解析任务，请检查账户额度和文件限制")
            return data["data"]
        except httpx.HTTPError:
            raise MinerUError(
                "MinerU 网络连接失败，可稍后继续；已取得正文仍可用"
            ) from None

    def parse(self, path, numbers, output, *, refresh=False):
        self.check()
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)
        jobfile = output / "cloud-task.json"
        resultfile = output / "result.zip"
        if refresh:
            jobfile.unlink(missing_ok=True)
            resultfile.unlink(missing_ok=True)
        if resultfile.is_file() and resultfile.stat().st_size <= MAX_RESULT:
            parsed = read_result(resultfile.read_bytes(), numbers, output / "images")
            self.check()
            return parsed
        try:
            job = json.loads(jobfile.read_text("utf-8"))
        except (FileNotFoundError, ValueError):
            job = {}
        if not job:
            subset = output / "selected-pages.pdf"
            split_pdf(path, numbers, subset)
            if subset.stat().st_size > 200 * 1024 * 1024:
                raise MinerUError("待上传的页面超过 MinerU 文件大小限制")
            data = self.api(
                "POST",
                "/file-urls/batch",
                {
                    "files": [{"name": "selected-pages.pdf", "is_ocr": True}],
                    "model_version": "vlm",
                    "enable_table": True,
                    "enable_formula": True,
                },
            )
            job = {
                "batch_id": data["batch_id"],
                "upload_url": _asset_url(data["file_urls"][0]),
                "uploaded": False,
            }
            atomic_json(jobfile, job)
        if not job.get("uploaded"):
            self.check()
            try:
                with (output / "selected-pages.pdf").open("rb") as stream:

                    def chunks():
                        while block := stream.read(256 * 1024):
                            self.check()
                            yield block

                    response = self.client.put(
                        _asset_url(job["upload_url"]),
                        content=chunks(),
                        headers={
                            "Content-Length": str(
                                (output / "selected-pages.pdf").stat().st_size
                            )
                        },
                    )
                if response.status_code not in (200, 201, 204):
                    jobfile.unlink(missing_ok=True)
                    raise MinerUError("MinerU 页面上传失败，下次重试将重新申请上传地址")
            except httpx.HTTPError:
                raise MinerUError("MinerU 页面上传中断，已保留重试进度") from None
            job = {"batch_id": job["batch_id"], "uploaded": True}
            atomic_json(jobfile, job)
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            result = self.api("GET", "/extract-results/batch/" + job["batch_id"]).get(
                "extract_result", []
            )
            record = result[0] if result else {}
            if record.get("state") == "failed":
                jobfile.unlink(missing_ok=True)
                raise MinerUError("MinerU 未能解析这组页面，可重试；已取得正文仍可用")
            if record.get("state") == "done":
                self.check()
                try:
                    with self.client.stream(
                        "GET", _asset_url(record["full_zip_url"])
                    ) as response:
                        if response.status_code != 200:
                            raise MinerUError("MinerU 解析结果下载失败")
                        blob = bytearray()
                        for block in response.iter_bytes():
                            self.check()
                            blob.extend(block)
                            if len(blob) > MAX_RESULT:
                                raise MinerUError("MinerU 解析结果过大")
                    temporary = output / "result.zip.partial"
                    temporary.write_bytes(blob)
                    temporary.replace(resultfile)
                    return read_result(bytes(blob), numbers, output / "images")
                except httpx.HTTPError:
                    raise MinerUError("MinerU 解析结果下载中断，可继续下载") from None
            self.wait(2)
        raise MinerUError("MinerU 尚未完成解析，已保存任务编号，下次启动继续查询")
