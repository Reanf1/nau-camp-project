"""用真实 OpenAI SDK + HTTP 假传输检查请求体、流式用量、限流与修复。"""
import json

import httpx
import openai
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.models import LLMCallLog
from app.services import llm_client
from conftest import BASE, METADATA, cloud, create, data, err, gen

GOOD = {"summary":[{"content":"同步进展。","evidence":[{"quote":"同步进展。","segment_index":0}]}],"items":[]}


def reply(raw, finish_reason="stop"):
    return httpx.Response(200,json={"id":"chat-1","object":"chat.completion","created":1,"model":"test",
        "choices":[{"index":0,"message":{"role":"assistant","content":raw},"finish_reason":finish_reason}],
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


def test_single_window_truncation_repair_omits_partial_output(client, config, monkeypatch):
    assert llm_client.CHUNK_CHARS == 5000
    mid = create(client, "同步进展。")["id"]
    partial = '{"summary":"残缺正文' + "甲" * 24500
    calls = use_fake(monkeypatch, config, [reply(partial, "length"), reply(json.dumps(GOOD))])
    data(gen(client, mid))
    messages = calls[1]["messages"]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert messages[1] == calls[0]["messages"][1] and "残缺正文" not in str(messages)
    assert "过长被截断" in messages[0]["content"] and "完整合规的 JSON" in messages[0]["content"]
    assert "已生效外部批复" in messages[0]["content"] and "不同截止时间" in messages[0]["content"]
    assert "紧凑 JSON" in messages[0]["content"] and "避免整段照抄" in messages[0]["content"]
    assert "每件各列一条 conclusion" in messages[0]["content"] and "已在会上得到明确解答" in messages[0]["content"]
    assert [(log.biz_type, log.finish_reason, log.status) for log in logs(client)] == [
        ("minutes_extract", "length", "failed"), ("minutes_extract", "stop", "success")
    ]


@pytest.mark.parametrize("one_speaker", [False, True], ids=["multiple-segments", "one-turn"])
def test_truncated_minutes_bisect_then_merge(client, config, monkeypatch, one_speaker):
    from types import SimpleNamespace

    quotes = ["决定逐件核对。", "决定批量核对。", "最终决定抽样复核。"]
    raw = "任枫：" + "".join(quotes) if one_speaker else "\n".join(quotes)
    indices = [0, 0, 0] if one_speaker else [0, 1, 2]
    mid = create(client, raw)["id"]
    responses = []
    for i, (quote, segment_index) in enumerate(zip(quotes, indices)):
        if i < 2:
            responses.append(reply('{"items":[', "length"))
        item = dict(item_type="conclusion", content=quote, evidence=[dict(quote=quote, segment_index=segment_index)],
                    owner=None, owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")
        responses.append(reply(json.dumps({"summary": {}, "items": [item]})))
    responses.append(reply('{"groups":[{"keep_id":3,"superseded_ids":[1,2]}]}'))
    calls = use_fake(monkeypatch, config, responses)

    # 可控时钟核对拆出的每个子窗和归并仍受同一整场截止时间约束。
    clock = [0]
    deadlines = []
    read = llm_client._read_completion
    def timed(client, cfg, messages, deadline, stats):
        deadlines.append(deadline)
        clock[0] += 1
        return read(client, cfg, messages, deadline, stats)
    monkeypatch.setattr(llm_client, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(llm_client, "_read_completion", timed)
    config.llm_timeout_seconds, config.llm_total_timeout_seconds = 6, 8
    progress = []
    token = llm_client.batch_progress.set(lambda i, n: progress.append((i, n)))
    try:
        out = data(gen(client, mid))
    finally:
        llm_client.batch_progress.reset(token)

    payloads = [json.loads(call["messages"][1]["content"]) for call in calls]
    assert all(len(call["messages"]) == 2 for call in calls)
    texts = ["".join(s["text"] for s in p["segments"]) for p in payloads[:-1]]
    assert texts[0] == texts[1] + texts[2] and texts[2] == texts[3] + texts[4]
    assert [texts[i].removeprefix("任枫：") for i in (1, 3, 4)] == quotes
    assert [payloads[i]["segments"][0]["segment_index"] for i in (1, 3, 4)] == indices
    assert [w["items"][0]["content"] for w in payloads[-1]["chunks"]] == quotes
    assert deadlines == [6, 7, 8, 8, 8, 8] and progress == [(1, 2), (2, 3), (3, 3)]
    records = logs(client)
    assert [r.finish_reason for r in records] == ["length", "stop", "length", "stop", "stop", "stop"]
    assert records[-1].biz_type == "minutes_merge"
    [final] = out["conclusions"]
    [ref] = final["source_refs"]
    assert (final["content"], ref["segment_index"], ref["quote"]) == (quotes[-1], indices[-1], quotes[-1])


@pytest.mark.parametrize("mode", ["merge", "invalid", "reversed", "deadline", "bad_request"])
def test_long_meeting_semantic_reduce_and_fallback(client, config, monkeypatch, mode):
    from types import SimpleNamespace

    decisions = ["采用集中校验。", "改为分组校验。"]
    assignments = ["林安负责整理核验记录。", "我负责汇总核验记录。"]
    discussions = ["梳理核验流程。", "讨论交付安排。"]
    notes = ["集中校验需要合并清单。", "是否需要抽查仍待确认。"]
    raw = "\n".join(f"{speaker}：{discussions[i]}会议决定{decisions[i]}{assignments[i]}{notes[i]}{'附' * 4600}。"
                    for i, speaker in enumerate(("周岚", "林安")))
    mid = create(client, raw)["id"]
    clock = [0]
    config.llm_timeout_seconds, config.llm_total_timeout_seconds = 9, 10
    monkeypatch.setattr(llm_client, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def respond(payload, attempt):
        if attempt <= 2:
            clock[0] += 4
            [seg] = payload["segments"]
            i = seg["segment_index"]
            assert i == attempt - 1 and len(seg["text"]) <= llm_client.CHUNK_CHARS
            def claim(quote):
                return dict(content=quote, evidence=[dict(segment_index=i, quote=quote)])
            conclusion, task = claim(decisions[i]), claim(assignments[i])
            fields = dict(owner=None, owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")
            items = [
                dict(conclusion, **fields, item_type="conclusion"),
                dict(task, **{**fields, "owner": "林安", "owner_status": "explicit"}, item_type="action_item"),
            ]
            if i == 1:
                items.append(dict(claim(notes[i]), **fields, item_type="question"))
            return dict(summary={"discussion": [claim(discussions[i])], "conclusions": [conclusion],
                                 "actions": [task], "other": [claim(notes[i])]}, items=items)
        first, last = payload["chunks"]
        assert all(set(chunk) == {"chunk_index", "items"} for chunk in (first, last))
        assert [first["chunk_index"], last["chunk_index"]] == [1, 2]
        previous, duplicate = first["items"]
        final, task, _ = last["items"]
        assert duplicate["evidence"] == [{"segment_index": 0, "quote": assignments[0]}]
        assert final["evidence"] == [{"segment_index": 1, "quote": decisions[1]}]
        groups = [
            dict(keep_id=final["id"], superseded_ids=[previous["id"]]),
            dict(keep_id=task["id"], duplicate_ids=[duplicate["id"]]),
        ]
        if mode == "invalid":
            # 非法归并不得部分生效，也不能凭空添加模型写入的引用。
            groups[-1]["evidence"] = [{"segment_index": 9, "quote": "未说过的话"}]
        if mode == "reversed" and attempt == 3:
            groups[0] = dict(keep_id=previous["id"], superseded_ids=[final["id"]])
        if mode == "deadline":
            clock[0] += 3
        if mode == "bad_request":
            raise openai.BadRequestError("上游拒绝归并请求", response=httpx.Response(
                400, request=httpx.Request("POST", "https://unit.test")), body={})
        return {"groups": groups}

    calls = cloud(monkeypatch, config, respond)
    progress = []
    token = llm_client.batch_progress.set(lambda i, n: progress.append((i, n)))
    try:
        out = data(gen(client, mid))
    finally:
        llm_client.batch_progress.reset(token)
    records = logs(client)
    attempts = 2 if mode in ("reversed", "invalid") else 1
    assert len(calls) == 2 + attempts and progress == [(1, 2), (2, 2)]
    assert [r.biz_type for r in records] == ["minutes_extract"] * 2 + ["minutes_merge"] * attempts
    if attempts == 2:
        assert records[-2].error_category == "invalid_output" and records[-1].retried
    if mode == "reversed":
        assert "不能取代更晚或同窗的 superseded_ids" in calls[-1][-1]["content"]
    assert records[-1].minutes_id == out["id"] and records[-1].prompt_version == "minutes-v3.8"
    if mode in ("merge", "reversed"):
        assert records[-1].status == "success"
        assert [i["content"] for i in out["conclusions"]] == decisions[1:]
        [task] = out["action_items"]
        lines = out["summary"].splitlines()
        assert any(line.startswith("本次会议主要讨论：") and "改为分组校验" in line for line in lines)
        assert "核心结论（共 1 项）：改为分组校验。" in lines
        assert any(line.startswith("行动待办") and "汇总核验记录" in line for line in lines)
        assert "其他重要信息：" + notes[1] in lines
        assert "集中校验" not in out["summary"] and "整理核验记录" not in out["summary"]
        assert [(r["segment_index"], r["quote"]) for r in task["source_refs"]] == list(enumerate(assignments))
        assert [r["quote"] for r in out["conclusions"][0]["source_refs"]] == decisions[1:]
    else:
        assert records[-1].status == "failed"
        assert records[-1].error_category == {"deadline": "50401", "bad_request": "42200", "invalid": "invalid_output"}[mode]
        assert [i["content"] for i in out["conclusions"]] == decisions and len(out["action_items"]) == 2


def test_reconciled_summary_prioritizes_final_decisions_without_reviving_old_overview(client, config, monkeypatch):
    routine = ["清单留档。", "沿用模板。", "规范编号。", "备份回执。"]
    pending = ["校验方式待审。", "交接地点待审。", "反馈周期待审。"]
    final = ["采用逐件校验。", "改由现场交接。", "按月汇总反馈。"]
    turns = ["顾朗：" + "".join(routine + pending), "任枫：" + "".join(final)]
    mid = create(client, "\n".join(turns))["id"]
    monkeypatch.setattr(llm_client, "CHUNK_CHARS", max(map(len, turns)))

    def answer(payload, _):
        if "chunks" in payload:
            first, last = payload["chunks"]
            return {"groups": [dict(keep_id=new["id"], superseded_ids=[old["id"]])
                               for old, new in zip(first["items"][len(routine):], last["items"])]}
        seg, = payload["segments"]
        idx = seg["segment_index"]
        items = []
        for text in (final if idx else routine + pending):
            items.append(dict(item_type="question" if text in pending else "conclusion", content=text,
                              evidence=[dict(quote=text, segment_index=idx)], owner=None, owner_status="unmentioned",
                              due_date_raw=None, due_date_status="unmentioned"))
        return dict(items=items, summary={"discussion": [dict(content=pending[0], evidence=items[-3]["evidence"])]}
                    if idx == 0 else {})

    cloud(monkeypatch, config, answer)
    out = data(gen(client, mid))
    assert [i["content"] for i in out["conclusions"]] == routine + final and not out["pending_items"]
    core = next(line for line in out["summary"].splitlines() if line.startswith("核心结论"))
    assert core == "核心结论（共 7 项）：" + "；".join(t.rstrip("。") for t in final + routine[:1]) + "。"
    assert "待审" not in out["summary"]
    assert any(r["segment_index"] == 1 and final[0] in r["quote"] for r in out["summary_source_refs"])


def test_merge_repair_reports_bad_order_and_mismatched_type_together(client, config, monkeypatch):
    first = ["暂定分批验收。", "复核由谁负责仍待确认。"]
    last = ["会议决定统一验收。", "我负责复核。"]
    turns = ["顾朗：" + "".join(first), "任枫：" + "".join(last)]
    mid = create(client, "\n".join(turns))["id"]
    monkeypatch.setattr(llm_client, "CHUNK_CHARS", max(map(len, turns)))

    def extraction(index, quotes, kinds):
        items = [dict(item_type=kind, content=q, evidence=[dict(quote=q, segment_index=index)],
                      owner="任枫" if kind == "action_item" else None,
                      owner_status="explicit" if kind == "action_item" else "unmentioned",
                      due_date_raw=None, due_date_status="unmentioned") for q, kind in zip(quotes, kinds)]
        return reply(json.dumps({"summary": {}, "items": items}))

    calls = use_fake(monkeypatch, config, [
        extraction(0, first, ["conclusion", "question"]), extraction(1, last, ["conclusion", "action_item"]),
        reply('{"groups":[{"keep_id":1,"superseded_ids":[3]},{"keep_id":4,"duplicate_ids":[2]}]}'),
        reply('{"groups":[{"keep_id":3,"superseded_ids":[1]},{"keep_id":4,"superseded_ids":[2]}]}'),
    ])
    out = data(gen(client, mid))
    assert len(calls) == 4
    prompt = calls[-1]["messages"][0]["content"]
    assert "综合重述" in prompt and "各项暂定事项均已" in prompt
    assert "所有独立结论、限定条件与例外" in prompt and "保留含未覆盖规则的条目" in prompt
    feedback = calls[-1]["messages"][-1]["content"]
    assert "第1组 keep_id=1(chunk 1, conclusion) 不能取代更晚或同窗的 superseded_ids=[3(chunk 2, conclusion)]" in feedback
    assert "第2组 keep_id=4(chunk 2, action_item) 与 duplicate_ids=[2(chunk 1, question)] 的 item_type 不一致" in feedback
    assert "前窗事项列入 superseded_ids" in feedback
    assert not out["pending_items"]
    assert [i["content"] for key in ("conclusions", "action_items") for i in out[key]] == last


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
                            "meeting_hour": "15:30", "participants": ["赵宁", "李航"]}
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
                                               ("明天","15:30","15:30"), (None," 0:01 ","00:01")])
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
    calls = use_fake(monkeypatch, config, [reply(json.dumps(GOOD, ensure_ascii=False))]*2 + [reply('{"groups":[]}')])
    result = data(gen(client, mid, mode="regenerate", confirm_overwrite=True, guidance=guidance))
    assert result["revision_no"] == first["revision_no"] + 1 and len(calls) == 3
    for call in calls:
        payload = json.loads(call["messages"][1]["content"])
        if expected is None:
            assert "user_guidance" not in payload
        else:
            assert payload["user_guidance"] == expected
            assert "user_guidance" in call["messages"][0]["content"]
        assert "guidance" not in payload["meeting"]


def test_invalid_guidance_leaves_saved_revision_and_mock_regeneration_is_stable(client):
    mid = create(client, "王悦负责准备海报。", participants=["王悦"])["id"]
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
                                           for summary in ({"discussion": [overview]}, second)] + [reply('{"groups":[]}')])
    result = data(gen(client, mid))
    assert len(calls) == 3 and result["prompt_version"] == "minutes-v3.8"
    assert "本次会议主要讨论：核对库存现状。" in result["summary"]
    assert "其他重要信息：租金待确认。" in result["summary"]
    assert [(r["segment_index"], r["anchor_texts"]) for r in result["summary_source_refs"]] == [
        (0, ["核对库存现状"]), (1, ["租金待确认"])]
    schema = llm_client.CloudExtraction.model_json_schema()
    assert schema["properties"]["summary"] == {"$ref": "#/$defs/SummarySections"}
    assert set(schema["$defs"]["SummarySections"]["properties"]) == {"discussion", "conclusions", "actions", "other"}


@pytest.mark.parametrize("provider", ["mock", "openai"])
@pytest.mark.parametrize("raw,expected", [
    ("林安：我念一下他的短信。张宁：材料昨天已提交。", ["林安"]),
    ("林安：张宁今天请假没来，我念一下他的短信。张宁：材料昨天已提交。", ["林安"]),
    ("参会人：林安、张宁（请假）、陈晗(缺席)\n林安：我来代读。\n张宁：收到。\n陈晗：同意。", ["林安"]),
    ("参会人：林安、张宁（未能出席）\n林安：下面读邮件。\n张宁：收到。", ["林安"]),
    ("林安：张宁没有参加本次会议，我读一下他的邮件。\n张宁：明天提交。", ["林安"]),
    ("出席人员：林安、张宁、陈晗\n说话人 1：陈晗未到场。", ["林安", "张宁"]),
    ("参会人：林安、张宁、陈晗\n林安：张宁、陈晗均缺席。", ["林安"]),
    ("参会人：林安、张宁、陈晗\n缺席人员：张宁、陈晗\n林安：我来说明。", ["林安"]),
    ("参会人：林安、张宁、陈晗\n缺席人员：张宁\n林安：我代读张宁的邮件。\n张宁：收到。", ["林安", "陈晗"]),
    ("参会人：林安、张宁（上次请假）、陈晗(昨日缺席)\n张宁：我负责提交。\n陈晗：我来汇报。", ["林安", "张宁", "陈晗"]),
    ("林安：张宁未参会，陈晗因病请假。\n张宁：请查收。\n陈晗：已转发。", ["林安"]),
    ("林安：陈晗没来。\n陈晗：代读他的留言。", ["林安"]),
    ("参会人：林安、张宁、陈晗\n林安：张宁缺席了昨天的例会，陈晗未能出席本次会议。", ["林安", "张宁"]),
    ("参会人：林安、张宁、陈晗\n林安：昨日收到通知张宁未能出席本次会议，陈晗缺席了上次会议。", ["林安", "陈晗"]),
    ("参会人：林安、张宁、陈晗\n林安：张宁、陈晗均缺席了上周的例会。", ["林安", "张宁", "陈晗"]),
    ("参会人：张宁、林安\n林安：张宁缺席了。\n张宁：我来汇报。", ["张宁", "林安"]),
    ("出席人员名单：林安、陈晗\n说话人 1：今天联系张宁。", ["林安", "陈晗"]),
])
def test_minutes_and_metadata_verify_same_attendees(client, config, monkeypatch, provider, raw, expected):
    if provider == "openai":
        people = ["林安", "张宁", "陈晗"]
        meta = dict(title=None, meeting_date=None, meeting_hour=None, participants=people)
        result = dict(participants=people, summary={}, items=[])
        use_fake(monkeypatch, config, [reply(json.dumps(body)) for body in (meta, result, result)])
    assert data(client.post(BASE + "/extract-metadata", json={"raw_text": raw}))["participants"] == expected
    for supplied in ([], ["用户填写"]):
        mid = create(client, raw, participants=supplied)["id"]
        data(gen(client, mid))
        assert data(client.get(f"{BASE}/{mid}"))["participants"] == (supplied or expected)
