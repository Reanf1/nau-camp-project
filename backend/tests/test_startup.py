"""在只含源码、启动器、建表 SQL 的临时目录启动真实 Uvicorn 进程。"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

from app.core.config import BACKEND_DIR


def test_run_entrypoint_and_frontend_contract(tmp_path, config):
    backend = tmp_path / "backend"
    backend.mkdir()
    shutil.copyfile(BACKEND_DIR / "run.py", backend / "run.py")
    for source in (BACKEND_DIR / "app").rglob("*.py"):
        target = backend / source.relative_to(BACKEND_DIR)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    (tmp_path / "db").mkdir()
    shutil.copyfile(BACKEND_DIR.parent / "db" / "schema.sql", tmp_path / "db" / "schema.sql")
    shutil.copytree(BACKEND_DIR.parent / "db" / "migrations", tmp_path / "db" / "migrations")
    env = dict(os.environ, LLM_MODE="mock", DATABASE_URL=config.database_url, APP_HOST="127.0.0.1")
    process = subprocess.Popen([sys.executable, "backend/run.py", "--port", "0"], cwd=tmp_path, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        log_file = tmp_path / "logs" / "backend.log"
        end = time.monotonic() + 25
        while time.monotonic() < end:
            log = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
            assert process.poll() is None, log
            address = re.search(r"Uvicorn running on (http://127\.0\.0\.1:\d+)", log)
            if address:
                break
            time.sleep(.05)
        else:
            raise AssertionError("隔离后端未在时限内启动")
        base = address[1]
        with urlopen(base + "/health", timeout=3) as res:
            assert json.load(res)["data"] == {"database":"ok","status":"ok"}
        with urlopen(base + "/openapi.json", timeout=3) as res:
            contract = json.load(res)
        paths = contract["paths"]
        assert sum(len(ops) for ops in paths.values()) == 53
        assert "post" in paths["/api/v1/speech/transcribe"]
        assert "post" in paths["/api/v1/meetings/parse-document"]
        create_json = paths["/api/v1/meetings"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        assert {"speech_job_id", "speaker_map", "uncertain_segments"} <= create_json["properties"].keys()
        assert "patch" in paths["/api/v1/meetings/{meeting_id}"]
        metadata_url = "/api/v1/meetings/extract-metadata"
        schema = paths[metadata_url]["post"]["responses"]["200"]["content"]["application/json"]["schema"]
        schemas = contract["components"]["schemas"]
        envelope = schemas[schema["$ref"].split("/")[-1]]
        metadata = schemas[envelope["properties"]["data"]["$ref"].split("/")[-1]]
        assert set(metadata["required"]) == {"title", "meeting_date", "meeting_hour", "participants"}
        stamp = schemas["DocumentOut"]["properties"]["created_at"]
        assert (stamp["type"], stamp["format"]) == ("string", "date-time")
        assert "anchor_texts" in schemas["Ref"]["properties"]
        for url in ["/api/v1/meetings", metadata_url, "/api/v1/meetings/{meeting_id}/documents"]:
            content = paths[url]["post"]["requestBody"]["content"]
            meta = {"title"} if url.endswith("/meetings") else set()
            assert set(content["application/json"]["schema"]["required"]) == (meta if meta else {"raw_text"})
            assert set(content["multipart/form-data"]["schema"]["required"]) == (meta if meta else {"file"})
            if url.endswith("/documents"):
                proof = {"speech_job_id", "speaker_map", "uncertain_segments"}
                assert proof <= content["application/json"]["schema"]["properties"].keys()
                assert not proof.intersection(content["multipart/form-data"]["schema"]["properties"])
            if meta:
                for mime, field in (("application/json", "raw_text"), ("multipart/form-data", "file")):
                    assert content[mime]["schema"]["anyOf"] == [{"required": ["meeting_datetime"]}, {"required": ["meeting_date", "meeting_hour"]}]
                    assert content[mime]["schema"]["allOf"][0]["else"]["required"] == [field]
        assert set(paths["/api/v1/minutes/{minutes_id}/export"]["get"]["responses"]["200"]["content"]) == {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet","text/markdown"}
        assert "trace_id=" in log_file.read_text(encoding="utf-8")
    finally:
        process.terminate()
        process.wait(timeout=10)
