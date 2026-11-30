"""用真实 OpenAI SDK + HTTP 假传输检查请求体、流式用量、限流与修复。"""
import json

import httpx
import openai
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.models import LLMCallLog
from app.services import llm_client
from conftest import BASE, METADATA, create, data, err, gen

GOOD = {"summary":[{"content":"同步进展。","evidence":[{"quote":"同步进展。","segment_index":0}]}],"items":[]}


def reply(raw):
    return httpx.Response(200,json={"id":"chat-1","object":"chat.completion","created":1,"model":"test",
        "choices":[{"index":0,"message":{"role":"assistant","content":raw},"finish_reason":"stop"}],
        "usage":{"prompt_tokens":9,"completion_tokens":5,"total_tokens":14,"prompt_tokens_details":{"cached_tokens":4}}})


def use_fake(monkeypatch, config, answers, streaming=False):
    config.llm_mode,config.llm_api_key,config.llm_stream_upstream = "openai",SecretStr("unit-test"),streaming
    calls = []
    def respond(req):
        calls.append(json.loads(req.content))
        r = answers[len(calls)-1]
        if isinstance(r,Exception):
            raise r
        return r
    def build(_):
        return openai.OpenAI(api_key="unit-test",base_url="https://unit.test/v1",max_retries=0,
                             http_client=httpx.Client(transport=httpx.MockTransport(respond)))
    monkeypatch.setattr(llm_client,"build_client",build)
    return calls


def logs(client):
    with client.app.state.db.read() as session:
        return list(session.scalars(select(LLMCallLog).order_by(LLMCallLog.id)))


def test_p1_11_retry_repair_and_usage(client,config,monkeypatch):
    mid = create(client,"同步进展。")["id"]
    limit = httpx.Response(429,headers={"Retry-After":"0.01"},json={"error":{"message":"limited"}})
    calls = use_fake(monkeypatch,config,[limit,reply('{"items":[]}'),reply(json.dumps(GOOD,ensure_ascii=False))])
    r = gen(client,mid)
    out = data(r)
    assert "本次会议主要讨论：同步进展。" in out["summary"].splitlines() and len(calls) == 3
    assert "summary" in calls[2]["messages"][-1]["content"]
    opts = calls[0]
    payload = json.loads(opts["messages"][1]["content"])
    assert payload["meeting"] == {**METADATA, "participants": []}
    assert payload["segments"][0]["text"] == "同步进展。"
    assert opts["response_format"] == {"type":"json_object"} and opts["temperature"] == 0.2
    assert opts["max_tokens"] == config.llm_max_tokens and opts["enable_thinking"] is False
    attempts = logs(client)
    assert [a.attempt_no for a in attempts] == [1,2,3]
    assert [a.status for a in attempts] == ["failed","failed","success"]
    assert all(a.trace_id == r.json()["trace_id"] for a in attempts)
    final = attempts[-1]
    assert final.retried and final.latency_ms >= 0 and final.finish_reason == "stop"
    assert (final.prompt_tokens,final.completion_tokens,final.cached_tokens) == (9,5,4)


@pytest.mark.parametrize("upstream,status,code,count",[
    (401,503,50301,1),(403,503,50301,1),(400,422,42200,1),(413,413,41300,1),
    (429,429,42901,3),(500,503,50301,3),("network",503,50301,3),("timeout",504,50401,3),("invalid",502,50201,2)])
def test_p1_11_provider_errors(client,config,monkeypatch,upstream,status,code,count):
    mid = create(client,"同步进展。")["id"]
    if upstream == "invalid":
        answer = reply("not json")
    elif upstream == "network":
        answer = httpx.ConnectError("simulated")
    elif upstream == "timeout":
        answer = httpx.ReadTimeout("simulated")
    else:
        answer = httpx.Response(upstream,headers={"Retry-After":"0"},json={"error":{"message":"simulated"}})
    calls = use_fake(monkeypatch,config,[answer]*count)
    err(gen(client,mid),status,code)
    assert len(calls) == len(logs(client)) == count
    assert data(client.get(f"{BASE}/{mid}/minutes"))["status"] == "failed"


def test_p1_11_retry_after_over_budget(client,config,monkeypatch):
    mid = create(client,"同步进展。")["id"]
    cfg = httpx.Response(429,headers={"Retry-After":"500"},json={})
    calls = use_fake(monkeypatch,config,[cfg])
    err(gen(client,mid),429,42901)
    assert len(calls) == 1


def test_p1_11_stream_ignores_reasoning_and_reads_usage(client,config,monkeypatch):
    mid = create(client,"同步进展。")["id"]
    parts = [
        {"choices":[{"index":0,"delta":{"reasoning_content":"private reasoning"},"finish_reason":None}]},
        {"choices":[{"index":0,"delta":{"content":json.dumps(GOOD,ensure_ascii=False)},"finish_reason":None}]},
        {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]},
        {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":3,"total_tokens":10,"prompt_tokens_details":{"cached_tokens":2}}}]
    sse = "".join("data: "+json.dumps({"id":"chat","created":1,"object":"chat.completion.chunk","model":"test",**p})+"\n\n" for p in parts)
    answers = [httpx.Response(200,headers={"Content-Type":"text/event-stream"},content=sse+"data: [DONE]\n\n")]
    calls = use_fake(monkeypatch,config,answers,True)
    assert "本次会议主要讨论：同步进展。" in data(gen(client,mid))["summary"].splitlines()
    assert calls[0]["stream_options"] == {"include_usage":True}
    log, = logs(client)
    assert log.ttft_ms is not None and log.cached_tokens == 2
    assert log.finish_reason == "stop" and "private reasoning" not in log.response_excerpt


def test_chunk_reduce_preserves_distinct_tasks(client,monkeypatch):
    monkeypatch.setattr(llm_client,"CHUNK_CHARS",13)
    mid = create(client,"王悦负责提交报告。\n陈晨负责收集预算。\n王悦负责提交报告。")["id"]
    m = data(gen(client,mid))
    assert len(logs(client)) == 3
    assert [t["owner"] for t in m["action_items"]] == ["王悦","陈晨"]


def test_provider_participants_and_confidence_repair(client, config, monkeypatch):
    mid = create(client, "会议形式：线上。\n李航：先按八十人准备。")["id"]
    quote = {"quote":"先按八十人准备。","segment_index":1}
    item = {"item_type":"conclusion","content":"按80人准备","confidence":101,"evidence":[quote],
            "owner":None,"owner_status":"unmentioned","due_date_raw":None,"due_date_status":"unmentioned"}
    result = {"participants":["会议形式","李航"," 李航 ","不在场"],"summary":[{"content":quote["quote"],"evidence":[quote]}],
              "items":[item]}
    invalid = reply(json.dumps(result, ensure_ascii=False))
    item["confidence"] = 85
    calls = use_fake(monkeypatch, config, [invalid, reply(json.dumps(result, ensure_ascii=False))])
    out = data(gen(client, mid))
    assert len(calls) == 2 and "confidence" in calls[-1]["messages"][-1]["content"]
    assert data(client.get(f"{BASE}/{mid}"))["participants"] == ["李航"]
    conclusion, = out["conclusions"]
    assert (conclusion["confidence"], conclusion["confirmation_source"]) == (85, "ai_confirmed")
