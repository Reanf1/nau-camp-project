"""所有 API 用例显式传入隔离配置，在临时数据库运行。"""
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.config import Settings
from app.main import create_app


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
