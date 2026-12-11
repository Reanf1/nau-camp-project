"""会议录音转写协议。仅百炼 API 收到 Bearer，文件上传及结果下载各用自己的凭证。"""
import base64
import time
from uuid import uuid4

import httpx

from app.core.errors import AppError


def merge_speaker_turns(sentences):
    turns = []
    for sentence in sentences:
        text = sentence["text"].strip()
        if not text:
            continue
        sid = sentence.get("speaker_id")
        speaker = f"说话人 {int(sid) + 1}" if sid is not None else None
        if speaker and turns and turns[-1]["speaker"] == speaker:
            previous = turns[-1]
            separator = ""
            if previous["text"][-1] not in "，。！？；：、,.!?;:…’”" and text[0] not in "，。！？；：、,.!?;:":
                separator = " " if previous["text"][-1].isascii() and text[0].isascii() else "，"
            elif previous["text"][-1] in ".!?,;:" and text[0].isascii() and text[0].isalnum():
                separator = " "
            previous["text"] += separator + text
            previous["end_ms"] = sentence.get("end_time")
        else:
            turns.append(dict(speaker=speaker, start_ms=sentence.get("begin_time"),
                              end_ms=sentence.get("end_time"), text=text))
    if not turns:
        raise AppError(502, 50202, "转写服务未返回可用文字")
    return "\n".join((t["speaker"] + "：" if t["speaker"] else "") + t["text"] for t in turns), turns


def require_available(config):
    if config.asr_mode != "mock":
        if not config.asr_api_key.get_secret_value():
            raise AppError(503, 50301, "尚未配置语音转写服务")
        if config.asr_provider not in ("dashscope", "openai_compatible"):
            raise AppError(503, 50301, "未配置支持的转写提供方")


def transcribe(config, path, mime):
    if config.asr_mode == "mock":
        return merge_speaker_turns([
            dict(speaker_id=0, begin_time=0, end_time=2600, text="今天确认下一步安排。"),
            dict(speaker_id=1, begin_time=2700, end_time=5200, text="我负责跟进后续工作。")])
    require_available(config)
    key = config.asr_api_key.get_secret_value()
    base = config.asr_base_url.rstrip("/")
    model = config.asr_model
    auth = {"Authorization": "Bearer " + key}
    deadline = time.monotonic() + config.asr_timeout_seconds

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise AppError(504, 50401, "转写超时")
        return seconds

    try:
        with httpx.Client() as client:
            def request(method, url, **kwargs):
                return client.request(method, url, timeout=remaining(), **kwargs)

            if config.asr_provider == "openai_compatible":
                with path.open("rb") as audio:
                    result = request("POST", base + "/audio/transcriptions", headers=auth, data={"model": model},
                                     files={"file": (path.name, audio, mime)}).raise_for_status().json()
                return merge_speaker_turns([{"text": result["text"]}])
            if "filetrans" not in model and not model.startswith(("paraformer", "fun-asr")):
                uri = f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")
                content = [{"type": "input_audio", "input_audio": {"data": uri}}]
                body = {"model": model, "input": {"messages": [{"role": "user", "content": content}]},
                        "parameters": {"format": path.suffix[1:], "speaker_diarization_enabled": True}}
                output = request("POST", base + "/services/aigc/multimodal-generation/generation", headers=auth,
                                 json=body).raise_for_status().json()["output"]
                return merge_speaker_turns(output.get("sentences") or [{"text": output["text"]}])

            policy = request("GET", base + "/uploads", headers=auth, params={"action": "getPolicy", "model": model}
                             ).raise_for_status().json()["data"]
            filename = uuid4().hex + path.suffix
            resource = policy["upload_dir"].rstrip("/") + "/" + filename
            form = {"OSSAccessKeyId": policy["oss_access_key_id"], "policy": policy["policy"],
                    "Signature": policy["signature"], "key": resource, "success_action_status": "200",
                    "x-oss-object-acl": policy["x_oss_object_acl"],
                    "x-oss-forbid-overwrite": policy["x_oss_forbid_overwrite"]}
            with path.open("rb") as audio:
                request("POST", policy["upload_host"], data=form, files={"file": (filename, audio, mime)}
                        ).raise_for_status()
            for diarize in (True, False):
                headers = {**auth, "X-DashScope-Async": "enable", "X-DashScope-OssResourceResolve": "enable"}
                response = request("POST", base + "/services/audio/asr/transcription", headers=headers,
                                   json={"model": model, "input": {"file_urls": ["oss://" + resource]},
                                         "parameters": {"diarization_enabled": diarize, "language_hints": ["zh"]}})
                if response.status_code in (401, 403, 429):
                    response.raise_for_status()
                result = response.json()
                if response.is_success:
                    task_id = result["output"]["task_id"]
                    while True:
                        result = request("GET", base + "/tasks/" + task_id, headers=auth).raise_for_status().json()
                        output = result["output"]
                        if output["task_status"] not in ("PENDING", "RUNNING"):
                            break
                        time.sleep(min(0.5, remaining()))
                    for file in output.get("results", []):
                        if output["task_status"] == "SUCCEEDED" and file.get("transcription_url"):
                            transcripts = request("GET", file["transcription_url"], follow_redirects=True).raise_for_status().json()["transcripts"]
                            sentences = [s for t in transcripts for s in (t.get("sentences") or [{"text": t["text"]}])]
                            return merge_speaker_turns(sorted(sentences, key=lambda s: s.get("begin_time", 0)))
                output = result.get("output", {})
                errors = [result, output, *output.get("results", [])]
                detail = " ".join(str(e.get(k, "")) for e in errors for k in ("code", "message")).lower()
                if not diarize or not any(k in detail for k in ("diariz", "channel", "stereo", "声道", "说话人")):
                    break
            raise AppError(502, 50202, "百炼录音转写失败")
    except httpx.TimeoutException as exc:
        raise AppError(504, 50401, "转写超时") from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403):
            raise AppError(503, 50301, "语音转写服务授权不可用") from exc
        if exc.response.status_code == 429:
            raise AppError(429, 42901, "语音转写服务限流，请稍后重试") from exc
        raise AppError(502, 50202, "语音转写服务响应异常") from exc
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise AppError(502, 50202, "语音转写服务响应异常") from exc
