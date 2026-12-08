from unittest.mock import patch

import httpx
import numpy as np
import pytest
from safetensors.numpy import save_file
from huggingface_hub.errors import LocalEntryNotFoundError
from test_staged_index import runtime
from zotero_research.pdf_models import MODELS, PdfModelsUnavailable, pdf_artifacts
from zotero_research.stages import StageRegistry


def fixture_snap(root, spec):
    root.mkdir(exist_ok=True, parents=True)
    for name in spec[2]:
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        if path.suffix == ".json":
            path.write_text('{"model_type":"fixture"}', "utf-8")
        else:
            save_file({"weight": np.ones((2, 2), dtype=np.float32)}, str(path))


def test_complete_snapshots_and_prepared_bundle_never_request_remote_revision(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "component"))
    spec = ("example/layout", "main", ("config.json", "model.safetensors"))
    local = tmp_path / "cache"
    fixture_snap(local, spec)
    with patch("huggingface_hub.snapshot_download", return_value=str(local)) as lookup:
        root = pdf_artifacts((spec,))
        lookup.assert_called_once_with(
            repo_id=spec[0], revision="main", local_files_only=True
        )
    with patch(
        "huggingface_hub.snapshot_download",
        side_effect=AssertionError("Network or lookup on warm path"),
    ):
        assert pdf_artifacts((spec,)) == root
    # An interrupted or damaged preparation can be repaired from the intact cache.
    (root / "example--layout/model.safetensors").unlink()
    with patch("huggingface_hub.snapshot_download", return_value=str(local)) as lookup:
        assert pdf_artifacts((spec,)) == root
        assert lookup.call_args.kwargs["local_files_only"]


def test_partial_cache_outage_then_successful_cold_bootstrap(tmp_path, monkeypatch):
    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "component"))
    spec = ("example/table", "tag", ("weights.safetensors", "config.json"))
    origin = tmp_path / "cache"
    origin.mkdir()
    (origin / "config.json").write_text("{}", "utf-8")

    def outage(**opts):
        if opts.get("local_files_only"):
            return str(origin)
        raise httpx.ProxyError("502 Bad Gateway")

    with patch("huggingface_hub.snapshot_download", side_effect=outage):
        with pytest.raises(PdfModelsUnavailable, match="example/table"):
            pdf_artifacts((spec,))
    assert not list((tmp_path / "component").rglob("ready.json"))

    def recover(**opts):
        if opts.get("local_files_only"):
            raise LocalEntryNotFoundError("fresh installation")
        assert opts["allow_patterns"] == list(spec[2])
        fixture_snap(origin, spec)
        return str(origin)

    with patch("huggingface_hub.snapshot_download", side_effect=recover):
        assert (pdf_artifacts((spec,)) / "ready.json").is_file()


def test_shared_failure_waits_without_spending_pdf_retries_and_recovers(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    records = []
    for name in ("first", "second", "third"):
        path = tmp_path / (name + ".pdf")
        path.write_bytes(b"%PDF-1.7")
        records.append(
            dict(
                library_id=1,
                item_key="I" + name,
                attachment_key=name,
                path=str(path),
                title=name,
            )
        )
    r.reconcile(records)

    def unavailable(row, stop):
        raise PdfModelsUnavailable("shared model unavailable")

    monkeypatch.setattr(rt.worker, "parse", unavailable)
    rt.worker.process(r.claim(False))
    assert all(
        row["status"] == "queued" and row["attempts"] == 0 for row in r.rows(True)
    )
    assert r.claim(False) is None and r.model_wait()["attempts"] == 1
    restart = StageRegistry(rt.directory)
    assert restart.claim(False) is None
    assert all("等待共享解析模型" in row["reason"] for row in restart.status())
    with r.connect() as db:
        lexical = r.rows(True)[-1]["source_id"]
        db.execute(
            "UPDATE attachments SET status='parsed',text_id='existing-text' WHERE source_id=?",
            (lexical,),
        )
    assert r.claim(False)["source_id"] == lexical
    with r.connect() as db:
        db.execute("UPDATE pdf_model_wait SET retry_at=0")
    probe = r.claim(False)
    assert probe and r.claim(False) is None
    with r.connect() as db:
        db.execute("DELETE FROM pdf_model_wait")
    assert r.claim(False) and r.model_wait() is None


def test_old_proxy_failures_recover_without_resetting_unrelated_documents(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    records = []
    for key in ("PROXY", "BROKEN"):
        path = tmp_path / (key + ".pdf")
        path.write_bytes(b"%PDF-1.7")
        records.append(
            dict(
                library_id=1,
                item_key="I" + key,
                attachment_key=key,
                path=str(path),
                title=key,
            )
        )
    r.reconcile(records)
    with r.connect() as db:
        db.execute("DROP TABLE pdf_model_wait")
        db.execute(
            "UPDATE attachments SET status='text_failed',attempts=3,sha256='retained-digest',reason=CASE attachment_key WHEN 'PROXY' THEN 'ProxyError: 502 Bad Gateway' ELSE 'invalid PDF' END"
        )
    rows = {
        row["attachment_key"]: row for row in StageRegistry(rt.directory).rows(True)
    }
    assert (
        rows["PROXY"]["status"],
        rows["PROXY"]["attempts"],
        rows["PROXY"]["sha256"],
    ) == ("queued", 0, "retained-digest")
    assert rows["BROKEN"]["status"] == "text_failed" and rows["BROKEN"]["attempts"] == 3


def test_local_model_contract_matches_the_bundled_parser():
    from docling.datamodel.pipeline_options import PdfPipelineOptions

    options = PdfPipelineOptions()
    layout = options.layout_options.model_spec
    assert (layout.repo_id, layout.revision) == MODELS[0][:2]
    assert (
        options.do_table_structure
        and options.table_structure_options.mode.value == "accurate"
    )


def unexpected_network_request():
    raise httpx.ProxyError("502 Bad Gateway")


def test_worker_propagates_an_unexpected_resource_proxy_fault_as_a_shared_wait():
    from zotero_research.pdf_job import run_interruptibly

    with pytest.raises(PdfModelsUnavailable):
        run_interruptibly(unexpected_network_request, (), lambda: False)
