"""在真实 ASGI WebSocket 会话上验证百炼帧、离线音频、插话与研判发布。"""

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from app.core.config import Settings
from app.services import decision_model, realtime
from app.services.mock_realtime import MockConnection
from conftest import API, data
from fastapi import WebSocketDisconnect
from pydantic import SecretStr
from websockets.sync.server import serve as local_server


def until(ws, kind):
    for _ in range(30):
        event = ws.receive_json()
        if event["type"] == kind:
            return event
        assert event["type"] != "error", event
    pytest.fail("未收到预期的实时事件 " + kind)


def test_mock_turn_modes_audio_and_verified_answers(client, decision_topic):
    with client.websocket_connect(decision_topic + "/realtime") as ws:
        ready = ws.receive_json()
        assert (ready["type"], ready["input_sample_rate"], ready["output_sample_rate"]) == (
            "session.ready",
            16000,
            24000,
        )
        ws.send_json({"type": "audio.append", "audio": "bad frame"})
        assert ws.receive_json()["code"] == 42200
        ws.send_json({"type": "session.configure", "mode": "manual", "unknown": True})
        assert ws.receive_json()["code"] == 42200
        ws.send_json({"type": "session.configure", "mode": "smart_turn"})
        assert ws.receive_json()["mode"] == "smart_turn"
        ws.send_json({"type": "session.configure", "mode": "manual"})
        assert ws.receive_json()["mode"] == "manual"
        ws.send_json({"type": "audio.append", "audio": "AAA="})
        ws.send_json({"type": "audio.commit"})
        assert until(ws, "conversation.item.input_audio_transcription.completed")["transcript"]
        call = until(ws, "tool_call_started")
        answer = until(ws, "decision_answer_ready")["answer"]
        assert call["request_id"] == answer["request_id"]
        assert data(client.get(f"{API}/decisions/{answer['id']}")) == answer
        transcript = until(ws, "response.audio_transcript.delta")["delta"]
        frame = until(ws, "response.audio.delta")
        assert len(base64.b64decode(frame["delta"])) % 2 == 0
        ws.send_json({"type": "playback", "played_text": transcript[:4], "played_ms": 80})
        ws.send_json({"type": "interrupt"})
        assert until(ws, "interrupted")["played_text"] == transcript[:4]
        ws.send_json(
            {"type": "session.configure", "mode": "server_vad", "threshold": 0.6, "silence_duration_ms": 100}
        )
        assert until(ws, "session.updated")["threshold"] == 0.6
        ws.send_json({"type": "audio.append", "audio": "AAA="})
        until(ws, "input_audio_buffer.speech_started")
        until(ws, "conversation.item.input_audio_transcription.completed")
        second = until(ws, "decision_answer_ready")["answer"]
        assert second["id"] != answer["id"]
        until(ws, "response.audio.delta")
        until(ws, "response.done")
        ws.send_json({"type": "close"})
        while ws.receive()["type"] != "websocket.close":
            pass
    assert len(data(client.get(decision_topic + "/decisions"))) == 2


@pytest.mark.parametrize(("mode", "text_ack", "explicit_cancel"), [
    ("server_vad", True, False), ("smart_turn", False, False), ("server_vad", False, True),
])
def test_realtime_upstream_contract_duplicate_tools_and_barge_in(
    client, config, decision_topic, monkeypatch, mode, text_ack, explicit_cancel
):
    frames = []

    class Wire(MockConnection):
        next_vad_response = False

        async def send(self, packet):
            msg = json.loads(packet)
            frames.append(msg)
            # 实际供应商可能直接关闭连接，因此这些旧协议帧必须完全消失。
            assert msg["type"] != "conversation.item.delete"
            assert not any(part["type"] == "input_audio" for part in msg.get("item", {}).get("content", []))
            await super().send(packet)

        def emit(self, kind, **fields):
            if kind == "response.audio.delta":
                super().emit(kind, **{**fields, "delta": "%%%"})
                fields["delta"] = fields["delta"][:80] + "\n" + fields["delta"][80:]
            super().emit(kind, **fields)
            if kind == "input_audio_buffer.speech_started":
                self.next_vad_response = True
            if kind == "response.created" and self.next_vad_response:
                self.next_vad_response = False
                # 旧回答的 done 已到达，新回答已经开始。错误不带请求或回答编号。
                super().emit("error", error={"code": "response_cancel_not_active"} if explicit_cancel
                             else {"message": "Cancellation failed: no active response"})
            if kind == "response.function_call_arguments.done":
                super().emit(kind, **fields)

    @asynccontextmanager
    async def connect(url, additional_headers, open_timeout):
        assert url.endswith("?model=qwen-audio-3.1-realtime-flash") and additional_headers == {
            "Authorization": "Bearer local"
        }
        source = Wire()
        try:
            yield source
        finally:
            await source.close()

    monkeypatch.setattr(realtime, "connect", connect)
    config.realtime_voice_mode = "cloud"
    config.realtime_voice_api_key = SecretStr("local")
    with client.websocket_connect(decision_topic + "/realtime") as ws:
        until(ws, "session.ready")
        msg = frames[0]["session"]
        assert msg["tools"][0]["name"] == "analyze_topic_materials" and "试验记录" in msg["instructions"]
        assert "插话或追问" in msg["instructions"]
        ws.send_json({"type": "session.configure", "mode": mode, "silence_duration_ms": 800})
        until(ws, "session.updated")
        assert (msg["voice"], msg["input_audio_format"], msg["output_audio_format"]) == (
            "longanqian_v3.1",
            "pcm",
            "pcm",
        )
        ws.send_json({"type": "text", "text": "材料之间有哪些分歧？"})
        until(ws, "decision_answer_ready")
        transcript = until(ws, "response.audio_transcript.delta")["delta"]
        until(ws, "response.audio.delta")
        played_ms = 100 if text_ack else 40
        ack = {"played_ms": played_ms, "played_text": transcript[:6] if text_ack else ""}
        ws.send_json({"type": "interrupt" if explicit_cancel else "playback", **ack})
        if explicit_cancel:
            assert until(ws, "interrupted")["played_ms"] == played_ms
        ws.send_json({"type": "audio.append", "audio": "AAA="})
        until(ws, "input_audio_buffer.speech_started")
        if not explicit_cancel:
            assert until(ws, "interrupted")["played_ms"] == played_ms
        # 浏览器清空队列后再附最终回执，不能二次取消或阻塞随后这轮普通话提问。
        ws.send_json(
            {"type": "interrupt", "played_ms": played_ms, "played_text": transcript[:6] if text_ack else ""}
        )
        until(ws, "conversation.item.input_audio_transcription.completed")
        second = until(ws, "decision_answer_ready")["answer"]
        until(ws, "response.audio.delta")
        ws.send_json({"type": "close"})
        while (packet := ws.receive())["type"] != "websocket.close":
            assert json.loads(packet["text"])["type"] != "error"
        assert packet["code"] == 1000
    outputs = [
        json.loads(e["item"]["output"])
        for e in frames
        if e.get("item", {}).get("type") == "function_call_output"
    ]
    assert len(outputs) == 2
    assert outputs[-1]["answer_id"] == second["id"]
    assert [a["id"] for a in data(client.get(decision_topic + "/decisions"))] == [
        o["answer_id"] for o in reversed(outputs)
    ]
    assert sum(e["type"] == "response.cancel" for e in frames) == int(explicit_cancel)
    assert outputs[-1].get("previously_heard_text") == (transcript[:6] if text_ack else None)


@pytest.mark.parametrize("acknowledge", [True, False])
def test_followup_after_response_done_observes_playback(client, decision_topic, acknowledge):
    with client.websocket_connect(decision_topic + "/realtime") as ws:
        until(ws, "session.ready")
        ws.send_json({"type": "text", "text": "比较材料里的数据"})
        first = until(ws, "decision_answer_ready")["answer"]
        transcript = until(ws, "response.audio_transcript.delta")["delta"]
        total = 0
        while True:
            event = ws.receive_json()
            if event["type"] == "response.done":
                break
            assert event["type"] == "response.audio.delta"
            total += len(base64.b64decode(event["delta"]))
        if acknowledge:
            ws.send_json({"type": "playback", "played_ms": total // 48, "played_text": transcript})
        ws.send_json({"type": "text", "text": "哪些条件还需要核实？"})
        interruptions = []
        while True:
            event = ws.receive_json()
            assert event["type"] != "error", event
            if event["type"] == "interrupted":
                interruptions.append(event)
            if event["type"] == "decision_answer_ready":
                assert event["answer"]["id"] != first["id"]
                break
        assert len(interruptions) == int(not acknowledge)
        ws.send_json({"type": "close"})
        while ws.receive()["type"] != "websocket.close":
            pass


def test_realtime_preflight_and_voice_capabilities(client, config):
    caps = data(client.get(API + "/system/capabilities"))
    assert caps["tts"]["voice"] == "Cherry" and caps["realtime_voice"]["available"]
    local = Settings(
        _env_file=None,
        database_url=config.database_url,
        storage_dir=config.storage_dir,
        dashscope_api_key=SecretStr("shared-test"),
    )
    assert local.realtime_voice_api_key.get_secret_value() == "shared-test"
    url = API + f"/topics/{data(client.post(API + '/topics', json={'title': '待补材料'}))['id']}"
    with client.websocket_connect(url + "/realtime") as ws:
        until(ws, "session.ready")
        ws.send_json({"type": "text", "text": "现在的条件充分吗？"})
        until(ws, "tool_call_started")
        assert until(ws, "error")["code"] == 42211
        ws.send_json({"type": "close"})
        while ws.receive()["type"] != "websocket.close":
            pass
    assert data(client.get(url + "/decisions")) == []
    with client.websocket_connect(API + "/topics/99999/realtime") as ws:
        assert ws.receive_json()["code"] == 40401
        assert ws.receive()["code"] == 1008
    config.realtime_voice_mode = "disabled"
    assert not data(client.get(API + "/system/capabilities"))["realtime_voice"]["available"]
    with client.websocket_connect(url + "/realtime") as ws:
        assert ws.receive_json()["code"] == 50301
        assert ws.receive()["code"] == 1011


def test_interrupt_during_slow_analysis_still_publishes(client, decision_topic, monkeypatch):
    entered, release = Event(), Event()
    original = decision_model.call

    def delayed(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(decision_model, "call", delayed)
    with client.websocket_connect(decision_topic + "/realtime") as ws:
        until(ws, "session.ready")
        ws.send_json({"type": "text", "text": "请比较材料"})
        call = until(ws, "tool_call_started")
        try:
            assert entered.wait(5)
            ws.send_json({"type": "interrupt"})
            until(ws, "interrupted")
            assert (
                data(client.get(decision_topic + "/decisions/requests/" + call["request_id"]))["stage"]
                == "calling_llm"
            )
        finally:
            release.set()
        answer = until(ws, "decision_answer_ready")["answer"]
        assert answer["request_id"] == call["request_id"]
        ws.send_json({"type": "close"})
        while (packet := ws.receive())["type"] != "websocket.close":
            assert json.loads(packet["text"])["type"] != "response.audio.delta"


def test_realtime_loopback_websocket_handshake(client, config, decision_topic):
    """真实 WebSocket 客户端连接本地临时端口，检查 HTTP 握手头与帧编码。"""
    received = []

    def provider(connection):
        received.append((connection.request.path, connection.request.headers["Authorization"]))
        for frame in connection:
            event = json.loads(frame)
            if event["type"] == "session.update":
                connection.send(json.dumps({"type": "session.updated"}))

    with local_server(provider, "127.0.0.1", 0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config.realtime_voice_mode = "cloud"
            config.realtime_voice_api_key = SecretStr("loopback-test")
            config.realtime_voice_ws_url = f"ws://127.0.0.1:{server.socket.getsockname()[1]}/realtime"
            with client.websocket_connect(decision_topic + "/realtime") as ws:
                until(ws, "session.ready")
                ws.send_json({"type": "close"})
                assert ws.receive()["type"] == "websocket.close"
            assert received == [("/realtime?model=qwen-audio-3.1-realtime-flash", "Bearer loopback-test")]
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_browser_origin_checked_before_upstream(client, decision_topic, monkeypatch):
    original = realtime.upstream
    connections = []

    def counted(config):
        connections.append(True)
        return original(config)

    monkeypatch.setattr(realtime, "upstream", counted)
    for origin, allowed in (
        ("https://public.example", False),
        ("http://172.32.0.1", False),
        ("null", False),
        ("https://localhost.example", False),
        ("http://10.260.0.1", False),
        ("http://localhost:5173", True),
        ("http://127.0.0.1", True),
        ("https://10.0.2.8", True),
        ("http://172.31.255.254:5173", True),
        ("https://192.168.1.2", True),
        (None, True),
    ):
        headers = {"Origin": origin} if origin else {}
        if origin:
            preflight = client.options(
                decision_topic, headers={**headers, "Access-Control-Request-Method": "GET"}
            )
            assert (preflight.headers.get("access-control-allow-origin") == origin) == allowed
        before = len(connections)
        if allowed:
            with client.websocket_connect(decision_topic + "/realtime", headers=headers) as ws:
                until(ws, "session.ready")
                ws.send_json({"type": "close"})
                assert ws.receive()["type"] == "websocket.close"
        else:
            with (
                pytest.raises(WebSocketDisconnect) as exc,
                client.websocket_connect(decision_topic + "/realtime", headers=headers),
            ):
                pytest.fail("该来源不应完成握手")
            assert exc.value.code == 1008
        assert len(connections) == before + int(allowed)


class HeldProvider(MockConnection):
    """回包由用例显式推进，确定性重现供应商尚未确认的窗口。"""

    def __init__(self):
        super().__init__()
        self.sent = []

    async def send(self, packet):
        event = json.loads(packet)
        self.sent.append(event)
        if event["type"] == "session.update":
            self.emit("session.updated")

    def creates(self):
        return [e["event_id"] for e in self.sent if e["type"] == "response.create"]


def session_for(config, provider):
    messages = asyncio.Queue()
    ws = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=config, db=None)), send_json=messages.put
    )
    session = realtime.Session(ws, 1, provider, "")
    session.ready = True
    return session, messages


@pytest.mark.parametrize("terminal", ["done", "cancel_error", "speech_started"])
def test_late_cancel_error_preserves_next_response_reservation(config, terminal):
    async def check():
        wire = HeldProvider()
        session, messages = session_for(config, wire)
        runner = asyncio.create_task(session.provider_loop())
        try:
            wire.emit("response.created", response={"id": "first"})
            await messages.get()
            wire.emit("response.audio.delta", response_id="first", item_id="spoken",
                      delta=base64.b64encode(bytes(48 * 40)).decode())
            await messages.get()
            ack = {"played_ms": 40, "played_text": ""}
            await session.interrupt(playback=ack)
            assert (await messages.get())["played_ms"] == 40 and session.cancel_id
            if terminal == "done":
                wire.emit("response.done", response={"id": "first", "status": "cancelled"})
            elif terminal == "speech_started":
                wire.emit("input_audio_buffer.speech_started")
                assert (await messages.get())["type"] == "input_audio_buffer.speech_started"
            else:
                wire.emit("error", error={"message": "no response to cancel"})
            wire.emit("session.updated")
            assert (await messages.get())["type"] == "session.updated"
            assert session.idle.is_set() and not session.cancel_id

            await session.create_response(text="请再核对下一项约束")
            reservation = session.create_id
            wire.emit("error", error={"code": "no_active_response"})
            wire.emit("session.updated")
            assert (await messages.get())["type"] == "session.updated"
            assert session.create_id == reservation and not session.idle.is_set()
            wire.emit("response.created", response={"id": "second"})
            await messages.get()
            # 浏览器迟到的首轮 40ms 回执，不能取消还没输出音频的新轮。
            await session.interrupt(playback=ack)
            assert session.response == "second" and not session.cancel_id
            wire.emit("error", error={"response_id": "second", "message": "request rejected"})
            assert (await messages.get())["code"] == 50203 and session.idle.is_set()
        finally:
            session.release_response()
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    asyncio.run(asyncio.wait_for(check(), 3))


def test_create_reservation_orders_text_audio_and_tool_reply(config):
    async def check():
        wire = HeldProvider()
        s, messages = session_for(config, wire)
        provider = asyncio.create_task(s.provider_loop())
        try:
            await s.create_response(text="第一条问题")
            next_turn = asyncio.create_task(s.create_response(commit=True))
            await asyncio.sleep(0)
            (first,) = wire.creates()
            assert not next_turn.done() and all(e["type"] != "input_audio_buffer.commit" for e in wire.sent)
            # 创建被拒绝也必须放行排队的输入，无需等待一个永远不会到来的 done。
            wire.emit("error", error={"event_id": first, "message": "request rejected"})
            assert (await messages.get())["code"] == 50203
            await next_turn
            second = wire.creates()[1]
            wire.emit("response.created", response={"id": "语音回答"})
            assert (await messages.get())["type"] == "response.created"
            continuation = asyncio.create_task(s.create_response(generation=s.generation))
            wire.emit("error", error={"event_id": first, "message": "迟到的首轮错误"})
            await asyncio.sleep(0)
            assert not continuation.done() and wire.creates() == [first, second]
            wire.emit("response.done", response={"id": "语音回答"})
            await continuation
            # 第三轮尚未收到 created 就直接失败；迟到的第二轮 done 不能释放第三轮。
            wire.emit("response.done", response={"id": "语音回答"})
            wire.emit("session.updated")
            assert (await messages.get())["type"] == "response.done"
            assert (await messages.get())["type"] == "session.updated" and not s.idle.is_set()
            wire.emit("response.done", response={"id": "直接拒绝", "status": "failed"})
            assert (await messages.get())["status"] == "failed" and s.idle.is_set()
            assert len(set(wire.creates())) == 3
            assert [e["type"] for e in wire.sent] == [
                "conversation.item.create",
                "response.create",
                "input_audio_buffer.commit",
                "response.create",
                "response.create",
            ]
            # 输入仍在传输时收到上游拒绝，失去占位的协程恢复后不能再创建回答。
            entered, resume = asyncio.Event(), asyncio.Event()
            send = wire.send

            async def delayed(packet):
                if json.loads(packet)["type"] == "conversation.item.create":
                    entered.set()
                    await resume.wait()
                await send(packet)

            wire.send = delayed
            user_turn = asyncio.create_task(s.create_response(text="再问"))
            await entered.wait()
            wire.emit("error", error={"message": "无法接受输入"})
            assert (await messages.get())["code"] == 50203
            resume.set()
            await user_turn
            assert s.idle.is_set() and len(wire.creates()) == 3
        finally:
            s.release_response()
            provider.cancel()
            await asyncio.gather(provider, return_exceptions=True)

    asyncio.run(asyncio.wait_for(check(), 3))


@pytest.mark.parametrize("end", ["disconnect", "await_created", "await_idle"])
def test_waiting_turn_disconnect_and_timeout(client, decision_topic, monkeypatch, end):
    closed, first_sent = Event(), Event()
    wire = HeldProvider()
    send = wire.send

    async def hold(packet):
        await send(packet)
        if json.loads(packet)["type"] == "response.create":
            if end == "await_idle":
                # 已创建的响应始终不结束，第二条问题等不到空闲轮次。
                wire.emit("response.created", response={"id": "第一轮"})
            first_sent.set()

    wire.send = hold

    @asynccontextmanager
    async def upstream(_):
        try:
            yield wire
        finally:
            closed.set()

    monkeypatch.setattr(realtime, "upstream", upstream)
    monkeypatch.setattr(realtime, "RESPONSE_WAIT_SECONDS", 4 if end == "disconnect" else 0.15)
    with client.websocket_connect(decision_topic + "/realtime") as ws:
        until(ws, "session.ready")
        ws.send_json({"type": "text", "text": "第一问"})
        assert first_sent.wait(1)
        if end == "await_idle":
            until(ws, "response.created")
        ws.send_json({"type": "text", "text": "第二问"})
        if end == "disconnect":
            ws.close()
        else:
            assert until(ws, "error")["code"] == 50401
            assert ws.receive()["code"] == 1011
        assert closed.wait(1)
    assert len(wire.creates()) == 1


def test_long_session_bounds_history_and_filters_late_events(config):
    async def check():
        wire = HeldProvider()
        s, messages = session_for(config, wire)
        executed = []

        async def analyze(cid, args, generation):
            executed.append(cid)

        s.analyze = analyze
        runner = asyncio.create_task(s.provider_loop())
        try:
            n = realtime.RECENT_LIMIT + 8
            for i in range(n):
                rid, cid = str(i), f"工具{i}"
                wire.emit("response.created", response={"id": rid})
                await messages.get()
                for _ in range(2):
                    wire.emit(
                        "response.function_call_arguments.done", name=realtime.TOOL["name"], call_id=cid
                    )
                # 用顺序送达的协议帧确认前面的工具事件均已交给会话。
                wire.emit("session.updated")
                assert (await messages.get())["type"] == "session.updated"
                await s.interrupt()
                assert (await messages.get())["type"] == "interrupted"
                cancel_id = s.cancel_id
                wire.emit("response.done", response={"id": rid})
                wire.emit("response.audio.delta", response_id=rid, delta="AAA=")
                wire.emit("error", error={"event_id": cancel_id, "message": "no active response"})
                wire.emit("session.updated")
                assert (await messages.get())["type"] == "session.updated"
                assert s.idle.is_set() and not s.cancel_id and not s.cancel_response
            wire.emit("response.function_call_arguments.done", name=realtime.TOOL["name"], call_id=cid)
            wire.emit("session.updated")
            await messages.get()
            assert executed == [f"工具{i}" for i in range(n)] and not s.work
            assert list(s.calls) == executed[-realtime.RECENT_LIMIT :]
            assert len(s.closed_responses) == len(s.retired_events) == realtime.RECENT_LIMIT
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    asyncio.run(asyncio.wait_for(check(), 3))
