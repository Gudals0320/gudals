"""끝에서 끝까지: 캐시된 진짜 MinerU zip을 API로 넣어 작업 → 서재 문서 → 파일까지(GPU 없이).

캐시(out/e2e/.work/mineru/*.zip)가 없으면 건너뛴다. PAPERPARSE_E2E_ZIP / PAPERPARSE_E2E_PDF로 바꿀 수 있다.
"""
import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from paperparse.app.server import create_app
from test_jobs import wait_for

REPO = Path(__file__).resolve().parents[1]
ZIP = Path(os.environ.get("PAPERPARSE_E2E_ZIP", str(REPO) + "/out/e2e/.work/mineru/"
                          "2016_Kim_Nonlinear_circuit_analysis_of_harmonic_currents.zip"))
PDF = Path(os.environ.get("PAPERPARSE_E2E_PDF", "D:/legacy/Scholar/2016_Kim_Nonlinear_circuit_analysis_of_harmonic_currents.pdf"))

pytestmark = pytest.mark.skipif(not ZIP.exists(), reason="캐시된 MinerU zip 없음")


def test_real_mineru_zip_job_end_to_end(tmp_path):
    pdf = PDF if PDF.exists() else None
    with TestClient(create_app(tmp_path / "home")) as c:
        r = c.post("/api/jobs", json={"inputs": [{"kind": "mineru_zip", "value": str(ZIP),
                                                  "pdf": str(pdf) if pdf else None}],
                                      "options": {"fix": False}})  # fix=False: MinerU(GPU)를 다시 부르지 않는다
        assert r.status_code == 201, r.text
        jid = r.json()["id"]
        with c.stream("GET", f"/api/jobs/{jid}/events") as s:
            text = "".join(s.iter_text())
        stages = [json.loads(line[6:]).get("stage") for line in text.splitlines() if line.startswith("data: ")]
        assert "import" in stages and "export" in stages and stages[-1] == "end"
        job = c.get(f"/api/jobs/{jid}").json()
        assert job["status"] == "done", job["error"]
        did = job["result"]["docs"][0]["doc_id"]
        info = c.get(f"/api/docs/{did}").json()
        doc = info["document"]
        assert info["doc"]["route"] == "mineru" and info["doc"]["pages"] == 13
        assert doc["meta"]["title"].startswith("Nonlinear circuit analysis")
        body = [b for b in doc["blocks"] if b["type"] in ("paragraph", "equation", "figure")]
        assert len(body) > 50 and all(b.get("page") and b.get("bbox") for b in body)
        fig = next(b for b in doc["blocks"] if b["type"] == "figure")
        assert c.get(f"/api/docs/{did}/files/{fig['content']}").status_code == 200
        paper = c.get(f"/api/docs/{did}/files/paper.md").text
        assert "<!-- p.2 -->" in paper and info["doc"]["tokens"]["paper"] > 5000
        names = zipfile.ZipFile(io.BytesIO(c.get(f"/api/docs/{did}/zip").content)).namelist()
        assert any(n.endswith("/paper.md") for n in names) and any("/images/" in n for n in names)
        if pdf:
            assert c.get(f"/api/docs/{did}/pdf").content[:4] == b"%PDF"
        # 남겨 둔 MinerU zip으로 다시 만들기(GPU 없이)
        rr = c.post(f"/api/docs/{did}/rerun", json={"options": {"fix": False}}).json()
        assert rr["inputs"][0]["kind"] == "mineru_zip"
        wait_for(lambda: c.get(f"/api/jobs/{rr['id']}").json()["status"] in ("done", "failed"), 120)
        assert c.get(f"/api/jobs/{rr['id']}").json()["status"] == "done"
        assert [d["id"] for d in c.get("/api/docs").json()["docs"]] == [did]
