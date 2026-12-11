"""离线百炼事件源。与真实连接共用代理、打断处理和持久化研判工具。"""

import asyncio
import base64
import json
from uuid import uuid4

from .answer_speech import tone


class MockConnection:
    def __init__(self):
        self.events = asyncio.Queue()
        self.turn = {}
        self.question = self.answer = self.response_id = ""
        self.playing = self.silence = None

    def emit(self, kind, **fields):
        self.events.put_nowait(json.dumps(dict(type=kind, **fields), ensure_ascii=False))

    async def recv(self):
        return await self.events.get()

    def commit(self):
        self.answer = ""
        self.question = "请根据主题材料说明目前的判断和需要核实的问题。"
        self.emit("conversation.item.input_audio_transcription.completed", transcript=self.question)

    async def automatic_turn(self):
        await asyncio.sleep(self.turn.get("silence_duration_ms", 800) / 1000)
        self.silence = None
        self.commit()
        await self.respond()

    async def respond(self):
        rid, iid = uuid4().hex, uuid4().hex
        self.response_id = rid
        self.emit("response.created", response={"id": rid})
        if self.answer:
            script, self.answer = self.answer, ""
            self.emit("response.output_item.added", response_id=rid, item={"id": iid, "type": "message"})
            self.emit("response.audio_transcript.delta", response_id=rid, item_id=iid, delta=script)
            chunk = base64.b64encode(tone()).decode()
            for _ in range(3):
                self.emit("response.audio.delta", response_id=rid, item_id=iid, delta=chunk)
                await asyncio.sleep(0.1)
        else:
            self.emit(
                "response.function_call_arguments.done",
                response_id=rid,
                call_id=uuid4().hex,
                name="analyze_topic_materials",
                arguments=json.dumps({"question": self.question}),
            )
        self.emit("response.done", response={"id": rid, "status": "completed"})

    def cancel_playing(self):
        if self.playing and not self.playing.done():
            self.playing.cancel()
            self.emit("response.done", response={"id": self.response_id, "status": "cancelled"})

    async def send(self, packet):
        e = json.loads(packet)
        kind = e["type"]
        if kind == "session.update":
            self.turn = e["session"].get("turn_detection")
            if self.silence:
                self.silence.cancel()
                self.silence = None
            self.emit("session.updated")
        elif kind == "conversation.item.create":
            item = e["item"]
            if item["type"] == "function_call_output":
                result = json.loads(item["output"])
                self.answer = result.get("speech_script") or result["message"]
            elif item.get("role") == "user" and len(item["content"]) == 1:
                self.question = item["content"][0]["text"]
                self.answer = ""
        elif kind == "input_audio_buffer.append" and self.turn:
            if self.silence:
                self.silence.cancel()
            else:
                self.emit("input_audio_buffer.speech_started")
                self.cancel_playing()
            self.silence = asyncio.create_task(self.automatic_turn())
        elif kind == "input_audio_buffer.commit":
            self.commit()
        elif kind == "response.create":
            self.playing = asyncio.create_task(self.respond())
        elif kind == "response.cancel":
            self.cancel_playing()

    async def close(self):
        tasks = [t for t in (self.silence, self.playing) if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
