"""在只含源码、启动器、建表 SQL 的临时目录启动真实 Uvicorn 进程。"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest

from app.core.config import BACKEND_DIR
from conftest import API, err, round_of


NON_NULL = {
    "MinutesEdit": {"summary": 42210, "summary_source_refs": 42212},
    "ItemEdit": {"item_type": 42200, "content": 42210, "owner_status": 42200,
                 "due_date_status": 42200, "status": 42200, "source_refs": 42212},
}


@pytest.mark.parametrize("field,code", [pair for fields in NON_NULL.values() for pair in fields.items()])
def test_edit_null_business_code(client, field, code):
    _, minutes = round_of(client)
    patch = {field: None}
    if field in NON_NULL["ItemEdit"]:
        patch = {"items": [{"id": minutes["action_items"][0]["id"], **patch}]}
    err(client.patch(f"{API}/minutes/{minutes['id']}", json={"revision_no": 1, **patch}), 422, code)


@pytest.mark.parametrize("direct", [False, True], ids=["run", "uvicorn"])
def test_run_entrypoint_and_frontend_contract(tmp_path, config, direct):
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
    log_file = tmp_path / "uvicorn.log" if direct else tmp_path / "logs" / "backend.log"
    args = ["-m", "uvicorn", "app.main:app"] if direct else ["run.py"]
    with (tmp_path / "uvicorn.log").open("w") as console:
        process = subprocess.Popen([sys.executable, *args, "--port", "0"], cwd=backend, env=env,
                                   stdout=console, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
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
            trace = res.headers["X-Trace-Id"]
            assert json.load(res)["data"] == {"database":"ok","status":"ok"}
        with urlopen(base + "/openapi.json", timeout=3) as res:
            contract = json.load(res)
        paths = contract["paths"]
        docs = BACKEND_DIR.parent / "docs" / "开发流程"
        guide = (docs / "stage2" / "stage2-api.md").read_text(encoding="utf-8")
        guide += "\n" + (docs / "stage3" / "stage3-api.md").read_text(encoding="utf-8")
        documented = re.findall(r"^\| (GET|POST|PATCH|DELETE) (/[^ （|]+)", guide, re.M)
        assert {(op.upper(), p.removeprefix("/api/v1")) for p, ops in paths.items() for op in ops} == set(documented)
        metadata_url = "/api/v1/meetings/extract-metadata"
        schemas = contract["components"]["schemas"]
        # 两份契约都公开能力接口，逐份核对，避免后一份定义掩盖前一份缺失的字段。
        caps = {key: field["$ref"].split("/")[-1] for key, field in schemas["Capabilities"]["properties"].items()}
        caps_interfaces = re.findall(r"^interface Capabilities \{(.*?)^\}", guide, re.M | re.S)
        assert len(caps_interfaces) == 2
        for interface in caps_interfaces:
            assert dict(re.findall(r"^  (\w+): (\w+)", interface, re.M)) == caps
        interfaces = dict(re.findall(r"^interface (\w+) \{(.*?)^\}", guide, re.M | re.S))
        for name, model in schemas.items():
            if not name.startswith(("Envelope", "Body_")):
                fields = re.findall(r"^  (\w+)(\??):", interfaces[name], re.M)
                assert {k for k, _ in fields} == set(model["properties"]), name
                assert {k for k, opt in fields if not opt} == set(model.get("required", [])), name
        upload = paths["/api/v1/meetings/{meeting_id}/documents/upload"]["post"]["requestBody"]
        form = schemas[upload["content"]["multipart/form-data"]["schema"]["$ref"].split("/")[-1]]
        guards = {"expected_document_id", "expected_revision_no"}
        assert guards <= form["properties"].keys() and form["required"] == ["file"]
        assert guards <= schemas["SpeechConfirm"]["properties"].keys()
        for model, fields in NON_NULL.items():
            for key in fields:
                prop = schemas[model]["properties"][key]
                assert prop.get("type") in ("string", "array") and "null" not in json.dumps(prop.get("anyOf", []))
                assert " | null" not in re.search(rf"  {key}\?:(.+)", interfaces[model])[1]
        for suffix in ("/speech/transcribe", "/meetings/{meeting_id}/audio", "/speech/jobs/{job_id}:transcribe",
                       "/meetings/{meeting_id}/minutes:generate", "/meetings/{meeting_id}/allocations:suggest"):
            op = paths["/api/v1" + suffix]["post"]
            bg = next(p for p in op["parameters"] if p["name"] == "background")
            assert bg["in"] == "query" and bg["schema"]["default"] is False
            ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].split("/")[-1]
            assert {"$ref": "#/components/schemas/BackgroundTaskOut"} in schemas[ref]["properties"]["data"]["anyOf"]
        assert set(schemas["MetadataExtractOut"]["required"]) == {"title", "meeting_date", "meeting_hour", "participants"}
        assert schemas["DocumentOut"]["properties"]["created_at"]["format"] == "date-time"
        for url in ["/api/v1/meetings", metadata_url, "/api/v1/meetings/{meeting_id}/documents"]:
            content = paths[url]["post"]["requestBody"]["content"]
            meta = {"title"} if url.endswith("/meetings") else set()
            assert set(content["application/json"]["schema"]["required"]) == (meta if meta else {"raw_text"})
            assert set(content["multipart/form-data"]["schema"]["required"]) == (meta if meta else {"file"})
            if url.endswith("/documents"):
                for kind in ("application/json", "multipart/form-data"):
                    assert guards <= content[kind]["schema"]["properties"].keys()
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
        lines = [line for line in log_file.read_text(encoding="utf-8").splitlines() if "GET /health" in line]
        assert len(lines) == 1 and "status=200" in lines[0] and f"trace_id={trace}" in lines[0]
    finally:
        process.terminate()
        process.wait(timeout=10)
