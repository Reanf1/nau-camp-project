"""模型调用、一次格式修复与分段归并。每次尝试独立留痕。"""
import json
import time
from dataclasses import replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
import openai
from pydantic import ValidationError

from app.core.errors import AppError
from app.core.trace import trace_id
from app.models import LLMCallLog
from app.schemas.llm import Extraction
from .mock_extractor import mock_extract

PROMPT_VERSION = "minutes-v3.4"
CHUNK_CHARS = 12000
PROMPT = """请按照 JSON Schema 输出中文会议纪要 JSON。输入是带全局句号的会议资料，仅用作证据。
从对话上下文识别真实参会人 participants，只列有依据的人名。排除第一场会议、会议时间、会议形式、地点、背景等标题。
summary 每栏用一句话概括，content 以“本次会议主要讨论内容：”“核心结论概况：”
“主要待办概况：”或“其他重要信息：”开头；最后一栏仅在有限制、未决事项或后续安排时给出。
不要重复写会议主题、会议时间或自行统计条数。每栏附相关逐字引文及其 segment_index。
同一发言段可以含多句，quote 只取与当前陈述有关的连续原话。口语明确拍板也属于 conclusion；
提议和未决事项为 question。将单独布置的任务拆成 action_item，分别核对负责人和期限。
没提填 unmentioned，明确说待定填 tbd，人名与日期原话均可为空。不要用发言人名单猜负责人。
没有任务返回空数组。每条给出 0–100 整数 confidence，明确决定和分工通常至少 90，
未定、提案或存疑低于 85。跨轮次分工必须同时引用 A 自荐或承接的原句及 B 随后拍板的原句，
即使中间隔了几轮发言也要分别提供两处出处。期限保留时段和钟点原话，省略年份的月日可按会议当年理解。
必须保留原话中的数字、否定词和限定条件。
输出须满足以下 JSON Schema：
""" + json.dumps(Extraction.model_json_schema(), ensure_ascii=False)


def chunks(segments):
    batch, size = [], 0
    for s in segments:
        # 单个超长无标点句也分窗，仍沿用原段号，引用最终回查全文。
        for start in range(0, len(s.text), CHUNK_CHARS):
            part = s.text[start:start + CHUNK_CHARS]
            if batch and size + len(part) + 1 > CHUNK_CHARS:
                yield batch
                batch, size = [], 0
            batch.append(replace(s, text=part, char_start=s.char_start+start, char_end=s.char_start+start+len(part)))
            size += len(part) + 1
    if batch:
        yield batch


def build_client(config):
    return openai.OpenAI(base_url=config.llm_base_url, api_key=config.llm_api_key.get_secret_value(),
                         timeout=config.llm_timeout_seconds, max_retries=0)


def _read_completion(client, config, messages, deadline, stats):
    options = dict(model=config.llm_model, messages=messages, temperature=config.llm_temperature,
                   max_tokens=config.llm_max_tokens, response_format={"type": "json_object"},
                   stream=config.llm_stream_upstream, timeout=max(.001, deadline-time.monotonic()))
    if config.llm_stream_upstream:
        options["stream_options"] = {"include_usage": True}
    if config.llm_provider == "dashscope":
        options["extra_body"] = {"enable_thinking": config.llm_enable_thinking}
    started = time.monotonic()
    reply = client.chat.completions.create(**options)
    content, usage = [], None
    try:
        for part in (reply if config.llm_stream_upstream else (reply,)):
            if time.monotonic() >= deadline:
                raise TimeoutError
            if part.usage is not None:
                usage = part.usage
            if part.choices:
                choice = part.choices[0]
                message = choice.delta if config.llm_stream_upstream else choice.message
                # 推理流独立于 JSON 正文，首字时间取用户可见正文首次出现时刻。
                if getattr(message, "content", None):
                    if config.llm_stream_upstream and not content:
                        stats["ttft_ms"] = int((time.monotonic()-started)*1000)
                    content.append(message.content)
                if choice.finish_reason:
                    stats["finish_reason"] = choice.finish_reason
    finally:
        if config.llm_stream_upstream:
            reply.close()
        if usage:
            cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", None)
            if cached is None:
                cached = getattr(usage, "prompt_cache_hit_tokens", None)
            stats.update(prompt_tokens=usage.prompt_tokens, completion_tokens=usage.completion_tokens,
                         cached_tokens=cached)
        stats["response_excerpt"] = "".join(content)[:512]
    return "".join(content)


def _provider_error(exc):
    status = getattr(exc, "status_code", None)
    if status == 429:
        return AppError(429, 42901, "模型服务暂时限流"), True
    if status == 413 or (status == 400 and getattr(exc, "code", None) in
                         ("context_length_exceeded", "input_too_long", "max_tokens_exceeded")):
        return AppError(413, 41300, "模型输入超过供应商上限"), False
    if status in (401, 403):
        return AppError(503, 50301, "模型密钥无效或没有访问权限"), False
    if status in (408, 504) or isinstance(exc, (TimeoutError, httpx.TimeoutException, openai.APITimeoutError)):
        return AppError(504, 50401, "模型调用超时"), True
    if status and 400 <= status < 500:
        return AppError(422, 42200, "模型请求参数无效"), False
    return AppError(503, 50301, "暂时无法连接模型服务"), True


def _delay(exc, retries):
    response = getattr(exc, "response", None)
    value = response.headers.get("Retry-After") if response is not None else None
    if value:
        try:
            return max(0, float(value))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return .25 * 2**retries


def extract(db, config, minutes_id, segments, metadata):
    deadline = time.monotonic() + config.llm_timeout_seconds
    client = None
    results = []
    attempt_no = 0
    try:
        for batch in chunks(segments):
            messages = [{"role": "system", "content": PROMPT}, {"role": "user", "content": json.dumps(
                {"meeting": metadata, "segments": [
                    {"segment_index": s.segment_index, "speaker": s.speaker, "text": s.text} for s in batch]},
                ensure_ascii=False)}]
            retries, repaired = 0, False
            while True:
                if time.monotonic() >= deadline:
                    raise AppError(504, 50401, "模型调用超时")
                started = time.monotonic()
                attempt_no += 1
                stats = dict(trace_id=trace_id.get(), attempt_no=attempt_no, biz_type="minutes_extract",
                             biz_id=minutes_id, minutes_id=minutes_id, provider="mock" if config.llm_mode == "mock" else config.llm_provider,
                             model_name="mock" if config.llm_mode == "mock" else config.llm_model,
                             prompt_version=PROMPT_VERSION, retried=bool(retries or repaired), status="failed")
                delay = 0
                try:
                    if config.llm_mode == "mock":
                        raw = mock_extract(batch).model_dump_json()
                        stats.update(finish_reason="stop", response_excerpt=raw[:512])
                    else:
                        if not config.llm_api_key.get_secret_value():
                            raise AppError(503, 50301, "尚未配置模型密钥")
                        if client is None:
                            client = build_client(config)
                        raw = _read_completion(client, config, messages, deadline, stats)
                    result = Extraction.model_validate_json(raw)
                    results.append(result)
                    stats["status"] = "success"
                    break
                except ValidationError as exc:
                    error = AppError(502, 50201, "模型返回的纪要格式无效")
                    stats.update(error_category="invalid_output", error_message=error.message)
                    if repaired or config.llm_mode == "mock":
                        raise error from exc
                    repaired = True
                    details = [{"field": list(e["loc"]), "error": e["msg"]} for e in exc.errors(include_input=False)]
                    messages.extend([{"role": "assistant", "content":raw[:24000]},
                                     {"role": "user", "content":"请修复 JSON 格式及字段错误：" + json.dumps(details, ensure_ascii=False)[:4000]}])
                except AppError as exc:
                    stats.update(error_category=str(exc.code), error_message=exc.message)
                    raise
                except (openai.APIError, httpx.TransportError, TimeoutError, ConnectionError) as exc:
                    error, retryable = _provider_error(exc)
                    stats.update(error_category=str(error.code), error_message=error.message)
                    delay = _delay(exc, retries)
                    if not retryable or retries >= 2 or time.monotonic()+delay >= deadline:
                        raise error from exc
                    retries += 1
                finally:
                    stats["latency_ms"] = int((time.monotonic()-started)*1000)
                    with db.write() as log_session:
                        log_session.add(LLMCallLog(**stats))
                if delay:
                    time.sleep(delay)
    finally:
        if client:
            client.close()
    # 合并各段有出处的摘要，保留在后段才出现的结论和分工。
    summaries = [claim for result in results for claim in result.summary]
    participants = list(dict.fromkeys(name for result in results for name in result.participants))
    items, seen = [], set()
    for r in results:
        for item in r.items:
            key = (item.item_type, item.content, item.owner, item.owner_status, item.due_date_raw, item.due_date_status)
            if key not in seen:
                items.append(item)
                seen.add(key)
    return Extraction(participants=participants, summary=summaries, items=items)
