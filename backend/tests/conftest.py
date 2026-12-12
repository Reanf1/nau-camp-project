"""所有 API 用例显式传入隔离配置，在临时数据库运行。"""
import json
import sys
import wave
from io import BytesIO
from uuid import uuid4

from pydantic import SecretStr
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.config import Settings
from app.main import create_app
from app.services import llm_client


@pytest.fixture
def config(tmp_path, monkeypatch):
    for key in Settings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)
        monkeypatch.delenv(key, raising=False)
    return Settings(_env_file=None, llm_mode="mock", storage_dir=tmp_path / "storage", database_url="sqlite:///" + (tmp_path/"test.db").as_posix())


@pytest.fixture
def client(config):
    with TestClient(create_app(config)) as c:
        yield c


def data(response):
    assert response.status_code == 200, response.text
    envelope = response.json()
    assert envelope["code"] == 0
    assert envelope["trace_id"] == response.headers["x-trace-id"]
    return envelope["data"]


def err(response, status, code):
    assert response.status_code == status, response.text
    envelope = response.json()
    assert envelope["code"] == code
    assert envelope["trace_id"] == response.headers["x-trace-id"]


BASE = "/api/v1/meetings"
METADATA = {"title": "活动筹备会", "meeting_date": "2026-11-30", "meeting_hour": "15:00"}


def create(c, transcript, **kwargs):
    return data(c.post(BASE, json={**METADATA, "raw_text": transcript, **kwargs}))


def gen(c, mid, **kwargs):
    return c.post(f"{BASE}/{mid}/minutes:generate", json=kwargs)


API = "/api/v1"
PROJECTS = API + "/projects"
FIRST = "王悦：我负责整理报名名单。\n陈晨：会议决定采用蓝色方案。"


def uid():
    return str(uuid4())


def project(c, name="活动筹备"):
    return data(c.post(PROJECTS, json={"name": name}))["id"]


def round_of(c, raw=FIRST, pid=None, **metadata):
    m = create(c, raw, project_id=pid, **metadata)
    mid = m["id"]
    return mid, data(gen(c, mid))


def cloud(monkeypatch, config, answer):
    """替换模型传输层；真实提示词、JSON 解析、一次修复与数据库写入仍贯通。"""
    config.llm_mode, config.llm_api_key = "openai", SecretStr("local-test")
    class Client:
        def close(self):
            pass
    monkeypatch.setattr(llm_client, "build_client", lambda _: Client())
    calls = []
    def respond(client, cfg, messages, deadline, stats):
        calls.append([m.copy() for m in messages])
        return json.dumps(answer(json.loads(messages[1]["content"]), len(calls)), ensure_ascii=False)
    monkeypatch.setattr(llm_client, "_read_completion", respond)
    return calls


def confirm_body(c, mid, *choices):
    current = data(c.get(f"{BASE}/{mid}/allocations"))
    return dict(
        request_id=uid(),
        expected_allocation_revision=current["allocation_revision"],
        expected_minutes_revision=current["minutes_revision"],
        allocations=list(choices),
    )


def choice(iid, pid, action, *, target=None, **patch):
    kind = action.split("_")[-1]
    result = dict(minutes_item_id=iid, decision="assign_existing", project_id=pid, target_action=action)
    if patch:
        result[kind + "_payload"] = patch
    if target:
        result["target_" + kind + "_id"] = target
    return result


def apply(c, mid, *choices):
    return data(c.post(f"{BASE}/{mid}/allocations:confirm", json=confirm_body(c, mid, *choices)))


def wav_file(frames=100, rate=8000):
    buf = BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, rate, frames, "NONE", ""))
        f.writeframes(bytes(2 * frames))
    return buf.getvalue()


def resolve_stale(client, pid, item, decision):
    """用页面读到的整组事件核对这次处置。"""
    body = {k: item[k] for k in ("entity_type", "entity_id", "source_meeting_id")}
    body.update(expected_event_ids=item["event_ids"], decision=decision)
    return data(client.post(f"{PROJECTS}/{pid}/stale-items:resolve", json=body))


@pytest.fixture
def decision_topic(client):
    """三份独立版本，故意留有跨材料冲突和待核实条件。"""
    topic = data(client.post(API+"/topics", json={"title":"深空载荷评估"}))
    url = API+f"/topics/{topic['id']}"
    for title, text in (("试验记录","🌒样机完成试验。工作温度为30度。"),
                        ("设计要求","工作温度为40度。"),
                        ("复核清单","长期可靠性待确认。")):
        data(client.post(url+"/materials",json={"title":title,"text":text}))
    return url
