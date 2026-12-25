"""用真实 FastAPI 入口验收教学包。只在本地进程调用，不启动 HTTP 监听。"""
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from chatbi_demo_agent.server import app


if __name__ == "__main__":
    root = Path(os.environ["DATA_AGENT_RELEASE"])
    question = "R12320411467389527W_2026061061000101 对应哪项检查？"
    output = {}
    with TestClient(app) as client:
        for view in ("current", "before_exam", "before_ingest", "as_known_then", "correction"):
            req = {"request": question, "evidence_view": view}
            response = client.post("/api/chat", json=req)
            assert response.status_code == 200
            data = response.json()
            assert data["route"] == "reasoning" and not data["tool_traces"]
            assert data["outcome"] == ("no_data" if view == "correction" else "success")
            row = data["steps"][0]["output"]
            assert row["source"] == "Doris" and row["view"] == view
            assert ("DR右髋关节正侧位" in response.text) == (view in ("current", "as_known_then"))
            output[view] = dict(input=req, outcome=data["outcome"], output=row)
            print(view, data["outcome"], row["source"], len(row["citations"]), row["facts"])
        assert output["current"]["output"]["context"] == output["as_known_then"]["output"]["context"]
        assert not output["correction"]["output"]["context"]
        assert client.post("/api/chat", json=dict(req, evidence_view="other")).status_code == 422
        assert client.post("/api/chat", json=dict(req, explore=True)).status_code == 400
    (root.parent / (root.name+"-api.json")).write_text(json.dumps(output, indent=2, ensure_ascii=False)+"\n")
