"""Kill a real worker process during an embedding batch, then reopen its real stores."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

from test_staged_index import runtime, attached

CHILD = r"""
import json,os,sys,time
from pathlib import Path
from unittest.mock import patch
from zotero_research.runtime import ProfileRuntime
from zotero_research.indexing import StagedWorker
from zotero_research.paths import profile
mode,folder=sys.argv[1:];folder=Path(folder)
with patch.object(StagedWorker,'start'):rt=ProfileRuntime(profile('test-stages'),'test-stages')
r=rt.registry
before=rt.base_rag().collection.count()
assert r.automatically_paused(), 'Restart must wait for Zotero'
r.lifecycle('restarted-'+mode,'active')
class Emb:
    embed_batch_size=1;service_id='crash-fixture';model_name='deterministic-local-fixture'
    count=0
    def get_text_embedding_batch(self,texts,**kw):
        self.count+=1
        with (folder/'requests.jsonl').open('a') as f:
            f.write(json.dumps({'mode':mode,'texts':texts})+'\n');f.flush();os.fsync(f.fileno())
        if mode=='kill' and self.count==2:
            (folder/'blocked').write_text('second request in flight')
            while True:time.sleep(.05)
        return [[.5,.2] for t in texts]
emb=Emb();rt.worker.embedding=lambda:emb
job=r.claim(True);assert job is not None
rt.worker.process(job,True)
(folder/'result.json').write_text(json.dumps({'before':before,'after':rt.base_rag().collection.count(),'state':r.rows()[0]['status'],'calls':emb.count,'vector_ready':r.snapshot({'mode':'all'})['coverage']['vector_ready']}))
"""


def test_sigkill_worker_preserves_committed_vectors_and_resumes_missing(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    rec, chunks = attached(rt, tmp_path)
    rt.registry.lifecycle("original", "active")
    rt.registry.lifecycle("original", "closing")
    script = tmp_path / "worker.py"
    script.write_text(CHILD)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        filter(
            None,
            [
                str(Path(__file__).resolve().parents[1] / "backend/src"),
                env.get("PYTHONPATH"),
            ],
        )
    )
    log = (tmp_path / "worker.log").open("w")
    p = subprocess.Popen(
        [sys.executable, str(script), "kill", str(tmp_path)],
        env=env,
        stdout=log,
        stderr=log,
    )
    try:
        deadline = time.monotonic() + 45
        while (
            not (tmp_path / "blocked").exists()
            and p.poll() is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.1)
        assert (tmp_path / "blocked").exists(), (tmp_path / "worker.log").read_text()
        # POSIX reports a negative signal; Windows TerminateProcess returns 1.
        p.kill()
        p.wait(10)
        assert p.returncode != 0
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(10)
        log.close()
    resumed = subprocess.run(
        [sys.executable, str(script), "resume", str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert resumed.returncode == 0, resumed.stderr
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["before"] == 1
    assert (
        result["after"] == len(chunks)
        and result["state"] == "ready"
        and result["vector_ready"] == 1
    )
    requests = [
        json.loads(x) for x in (tmp_path / "requests.jsonl").read_text().splitlines()
    ]
    first = requests[0]["texts"][0]
    assert all(first not in x["texts"] for x in requests if x["mode"] == "resume")
