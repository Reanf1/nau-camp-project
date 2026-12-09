"""在真实 ASGI WebSocket 会话上验证百炼帧、离线音频、插话与研判发布。"""

import base64
import json
from contextlib import asynccontextmanager
from threading import Event, Thread

import pytest
from app.core.config import Settings
from app.services import decision_model, realtime
from app.services.mock_realtime import MockConnection
from conftest import API, data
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


@pytest.mark.parametrize("text_ack", [True, False])
def test_realtime_upstream_contract_duplicate_tools_and_barge_in(
    client, config, decision_topic, monkeypatch, text_ack
):
    frames = []

    class Wire(MockConnection):
        async def send(self, packet):
            msg = json.loads(packet)
            frames.append(msg)
            # 实际供应商可能直接关闭连接，因此这些旧协议帧必须完全消失。
            assert msg["type"] != "conversation.item.delete"
            assert not any(part["type"] == "input_audio" for part in msg.get("item", {}).get("content", []))
            if msg["type"] == "response.cancel" and not text_ack:
                # VAD 已经终止上轮，只返回取消被拒的回包，无额外 response.done。
                self.playing.cancel()
                self.emit(
                    "error",
                    response_id=self.response_id,
                    error={"code": "response_cancel_not_active", "event_id": msg["event_id"]},
                )
            else:
                await super().send(packet)
                if msg["type"] == "response.cancel":
                    # 迟到的非致命取消回包不能误报为语音连接失败。
                    self.emit("error", error={"event_id": msg["event_id"], "message": "no active response"})

        def emit(self, kind, **fields):
            if kind == "response.audio.delta":
                super().emit(kind, **{**fields, "delta": "%%%"})
                fields["delta"] = fields["delta"][:80] + "\n" + fields["delta"][80:]
            super().emit(kind, **fields)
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
        ws.send_json({"type": "session.configure", "mode": "server_vad", "silence_duration_ms": 800})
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
        ws.send_json(
            {"type": "playback", "played_ms": played_ms, "played_text": transcript[:6] if text_ack else ""}
        )
        ws.send_json({"type": "audio.append", "audio": "AAA="})
        until(ws, "input_audio_buffer.speech_started")
        assert until(ws, "interrupted")["played_ms"] == played_ms
        # 浏览器清空队列后再附最终回执，不能二次取消或阻塞随后这轮普通话提问。
        ws.send_json(
            {"type": "interrupt", "played_ms": played_ms, "played_text": transcript[:6] if text_ack else ""}
        )
        until(ws, "conversation.item.input_audio_transcription.completed")
        second = until(ws, "decision_answer_ready")["answer"]
        until(ws, "response.audio.delta")
        ws.send_json({"type": "close"})
        while ws.receive()["type"] != "websocket.close":
            pass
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
    assert sum(e["type"] == "response.cancel" for e in frames) == 1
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
