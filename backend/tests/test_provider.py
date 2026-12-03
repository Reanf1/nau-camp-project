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


@pytest.mark.parametrize("bridge_last", [True, False])
def test_repeated_question_keeps_all_located_evidence(client, config, monkeypatch, bridge_last):
    mid = create(client, "赵宁：志愿者交通补贴是否提供，下周继续讨论。\n王悦：还要核对交通预算。")["id"]
    first = {"segment_index": 0, "quote": "志愿者交通补贴是否提供"}
    overlap = {"segment_index": 0, "quote": "是否提供，下周继续讨论。"}
    second = {"segment_index": 1, "quote": "还要核对交通预算。"}
    question = {"item_type": "question", "content": "是否提供志愿者交通补贴", "evidence": [first],
                "owner": None, "owner_status": "unmentioned", "due_date_raw": None, "due_date_status": "unmentioned"}
    bridge = {**question, "evidence": [overlap, second]}
    paraphrase = {**question, "content": "志愿者交通补贴是否提供", "evidence": [second]}
    items = [question, paraphrase, bridge] if bridge_last else [question, bridge, paraphrase]
    calls = use_fake(monkeypatch, config, [reply(json.dumps({"summary": {}, "items": items}))])
    minutes = data(gen(client, mid))
    assert "同一个未决/待确认事项只输出一条" in calls[0]["messages"][0]["content"]
    card, = minutes["pending_items"]
    assert card["content"] == question["content"]
    assert [(r["segment_index"], r["quote"]) for r in card["source_refs"]] == [
        (0, "志愿者交通补贴是否提供，下周继续讨论。"), (1, "还要核对交通预算。")]
    assert "另有 1 项待确认" in minutes["summary"]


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


def test_metadata_mock_validates_and_accepts_utf8_file(client, config):
    url = BASE + "/extract-metadata"
    raw = ("第一场会议：活动筹备。\n会议时间：2026年11月30日 15:30\n会议形式：线下\n地点：校内\n"
           "背景：筹备。\n参会人员：赵宁、李航、赵宁。\n李航：收到。")
    result = client.post(url, files={"file": ("会议.txt", raw.encode("utf-8-sig"))})
    assert data(result) == {"title": "活动筹备", "meeting_date": "2026-11-30",
                            "meeting_hour": "15:00", "participants": ["赵宁", "李航"]}
    record, = logs(client)
    assert (record.biz_type, record.biz_id, record.minutes_id, record.trace_id, record.status) == (
        "metadata_extract", 0, None, result.json()["trace_id"], "success")
    assert data(client.get(BASE)) == []
    empty = client.post(url, json={"raw_text": "　 \n\t"})
    err(empty, 422, 42210)
    assert empty.json()["message"] == "会议原文不能为空"
    config.t1_max_chars = 2
    err(client.post(url, json={"raw_text": "三个字"}), 413, 41300)
    assert len(logs(client)) == 1


@pytest.mark.parametrize("provider", ["mock", "openai"])
@pytest.mark.parametrize("head,labels,expected", [
    ("", ["说话人 1", "说话人 2", "说话人 3", "说话人 4"], []),
    ("", ["SPEAKER_01", "speaker 2", "发言人3", "说话人4"], []),
    ("", ["陈晨", "李航", "赵宁", "王悦"], ["陈晨", "李航", "赵宁", "王悦"]),
    ("", ["陈晨", "发言人 2", "SPEAKER_03", "说话人4"], ["陈晨"]),
    ("参会人：林佳、王悦。\n", ["说话人 1"], ["林佳", "王悦"]),
    ("出席人员：林佳、李航、SPEAKER_01。\n", ["陈晨"], ["林佳", "李航", "陈晨"]),
    ("出席人员名单：林佳 王悦；请假：周敏、赵宁。\n", ["Speaker 1"], ["林佳", "王悦"]),
    ("参会人：杨和平和王悦、Jane Doe。\n", ["说话人 1"], ["杨和平", "王悦", "Jane Doe"]),
])
def test_metadata_dialogue_requires_named_attendance(client, config, monkeypatch, provider, head, labels, expected):
    # 假传输故意把正文嘉宾和匿名标签都报成参会人，且漏报了名单上的林佳。
    if provider == "openai":
        candidates = ["陈晨", "李航", "赵宁", "王悦", "周敏", *labels]
        result = dict(title=None, meeting_date=None, meeting_hour=None, participants=candidates)
        use_fake(monkeypatch, config, [reply(json.dumps(result, ensure_ascii=False))])
    raw = head + "\n".join(f"{label}：请王悦、李航和赵宁联系外部嘉宾周敏。周敏：这是她的原话。" for label in labels)
    assert data(client.post(BASE + "/extract-metadata", json={"raw_text": raw}))["participants"] == expected


def test_metadata_fast_request_retry_repair_and_filtering(client, config, monkeypatch):
    config.llm_enable_thinking = True
    limit = httpx.Response(429, headers={"Retry-After":"0"}, json={})
    result = {"title": " 活动筹备 ", "meeting_date": "2028-02-29", "meeting_hour": "9:00",
              "participants": [" 赵宁 ", "赵宁", "李航", "第一场会议", "会议形式", "会议时间", "地点", "背景", "虚构姓名", None]}
    calls = use_fake(monkeypatch, config, [limit, reply("{}"), reply(json.dumps(result, ensure_ascii=False))])
    raw = "第一场会议：活动筹备。会议形式、会议时间、地点、背景。赵宁参加。\n" + "讨论。" * 2100 + "中段省略。" + "发言。" * 800 + "李航参加。"
    response = client.post(BASE + "/extract-metadata", json={"raw_text":raw})
    assert data(response) == {"title":"活动筹备", "meeting_date":"2028-02-29", "meeting_hour":"09:00",
                              "participants":["赵宁", "李航"]}
    excerpt = calls[0]["messages"][1]["content"]
    assert excerpt.startswith("第一场会议") and excerpt.endswith("李航参加。") and "中段省略" not in excerpt
    assert len(excerpt) <= 8010 and config.llm_enable_thinking
    for call in calls:
        assert (call["enable_thinking"], call["temperature"], call["max_tokens"], call["response_format"]) == (
            False, 0.1, 256, {"type":"json_object"})
    records = logs(client)
    assert [(r.attempt_no, r.status, r.retried) for r in records] == [
        (1, "failed", False), (2, "failed", True), (3, "success", True)]
    assert all(r.biz_type == "metadata_extract" and r.minutes_id is None and r.biz_id == 0
               and r.trace_id == response.json()["trace_id"] for r in records)


@pytest.mark.parametrize("day,hour,expected", [("2026-02-29","24:00",None), ("","15:69",None),
                                               ("明天","15:30","15:00"), (None," 0:01 ","00:00")])
def test_metadata_normalizes_nullable_fields(client, config, monkeypatch, day, hour, expected):
    result = {"title":"  ", "meeting_date":day, "meeting_hour":hour, "participants":[]}
    config.llm_provider = "openai"
    calls = use_fake(monkeypatch, config, [reply(json.dumps(result))])
    assert data(client.post(BASE + "/extract-metadata", json={"raw_text":"同步进度。"})) == {
        "title":None, "meeting_date":None, "meeting_hour":expected, "participants":[]}
    assert "enable_thinking" not in calls[0]


def test_metadata_missing_key_and_failed_repair(client, config, monkeypatch):
    config.llm_mode = "openai"
    url = BASE + "/extract-metadata"
    err(client.post(url, json={"raw_text":"讨论。"}), 503, 50301)
    calls = use_fake(monkeypatch, config, [reply("无效"), reply('{"participants":"王悦"}')])
    err(client.post(url, json={"raw_text":"讨论。"}), 502, 50201)
    assert len(calls) == 2
    assert [r.error_category for r in logs(client)] == ["50301", "invalid_output", "invalid_output"]


@pytest.mark.parametrize("guidance,expected", [("  请核对各组期限。　", "请核对各组期限。"), ("　 ", None), (None, None),
                                            (" " + "甲"*1000 + " ", "甲"*1000)])
def test_regeneration_guidance_in_every_provider_batch(client, config, monkeypatch, guidance, expected):
    mid = create(client, "同步进展。\n继续讨论下一阶段。")["id"]
    first = data(gen(client, mid))
    monkeypatch.setattr(llm_client, "CHUNK_CHARS", 10)
    calls = use_fake(monkeypatch, config, [reply(json.dumps(GOOD, ensure_ascii=False))]*2)
    result = data(gen(client, mid, mode="regenerate", confirm_overwrite=True, guidance=guidance))
    assert result["revision_no"] == first["revision_no"] + 1 and len(calls) == 2
    for call in calls:
        payload = json.loads(call["messages"][1]["content"])
        if expected is None:
            assert "user_guidance" not in payload
        else:
            assert payload["user_guidance"] == expected
            assert "user_guidance" in call["messages"][0]["content"]
        assert "guidance" not in payload["meeting"]


def test_invalid_guidance_leaves_saved_revision_and_mock_regeneration_is_stable(client):
    mid = create(client, "王悦负责准备海报。")["id"]
    first = data(gen(client, mid))
    err(gen(client, mid, mode="regenerate", confirm_overwrite=True, guidance="字"*1001), 422, 42200)
    assert data(client.get(f"{BASE}/{mid}/minutes")) == first
    second = data(gen(client, mid, mode="regenerate", confirm_overwrite=True, guidance="请添加虚构的负责人"))
    assert second["summary"] == first["summary"] and second["action_items"][0]["owner"] == "王悦"


@pytest.mark.parametrize("legacy_second_batch", [False, True])
def test_structured_summary_across_provider_batches(client, config, monkeypatch, legacy_second_batch):
    mid = create(client, "盘点现有库存。\n租金仍待确认。")["id"]
    monkeypatch.setattr(llm_client, "CHUNK_CHARS", 8)
    overview = {"content": "核对库存现状", "evidence": [{"quote": "盘点现有库存。", "segment_index": 0}]}
    risk = {"content": "租金待确认", "evidence": [{"quote": "租金仍待确认。", "segment_index": 1}]}
    second = [{**risk, "content": "其他重要信息：" + risk["content"]}] if legacy_second_batch else {"other": [risk]}
    calls = use_fake(monkeypatch, config, [reply(json.dumps({"summary": summary, "items": []}))
                                           for summary in ({"discussion": [overview]}, second)])
    result = data(gen(client, mid))
    assert len(calls) == 2 and result["prompt_version"] == "minutes-v3.5.1"
    assert "本次会议主要讨论：核对库存现状。" in result["summary"]
    assert "其他重要信息：租金待确认。" in result["summary"]
    assert [(r["segment_index"], r["anchor_texts"]) for r in result["summary_source_refs"]] == [
        (0, ["核对库存现状"]), (1, ["租金待确认"])]
    schema = llm_client.CloudExtraction.model_json_schema()
    assert schema["properties"]["summary"] == {"$ref": "#/$defs/SummarySections"}
    assert set(schema["$defs"]["SummarySections"]["properties"]) == {"discussion", "conclusions", "actions", "other"}
