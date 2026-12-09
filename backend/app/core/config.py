"""应用配置。测试通过应用工厂显式传入 Settings(_env_file=None)。"""
import re
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


# HTTP 与 WebSocket 共用浏览器来源白名单，IP 各段必须是合法的十进制八位组。
_OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])"
ALLOWED_ORIGIN = re.compile(
    rf"https?://(?:localhost|127\.0\.0\.1|10(?:\.{_OCTET}){{3}}|192\.168(?:\.{_OCTET}){{2}}|"
    rf"172\.(?:1[6-9]|2[0-9]|3[01])(?:\.{_OCTET}){{2}})(?::[0-9]+)?"
)


AUDIO_FORMATS = ("mp3", "wav", "m4a", "ogg", "flac", "aac", "webm")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    app_host: str = "127.0.0.1"
    app_port: int = 8000
    log_level: str = "info"
    database_url: str = "sqlite:///./peixun.db"
    dashscope_api_key: SecretStr = SecretStr("")
    dashscope_region: str = "cn-beijing"
    dashscope_workspace_id: str = ""
    llm_mode: Literal["mock", "openai"] = "mock"
    llm_provider: str = "dashscope"
    llm_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "deepseek-v4.1-flash-1017"
    llm_decision_model: str = ""
    llm_enable_thinking: bool = False
    llm_decision_enable_thinking: bool = False
    llm_temperature: float = 0.2
    llm_max_tokens: int = Field(8192, gt=0)
    llm_stream_upstream: bool = True
    llm_total_timeout_seconds: float = Field(600, gt=0)
    llm_timeout_seconds: float = Field(90, gt=0)
    asr_mode: Literal["mock", "cloud"] = "mock"
    asr_provider: str = "dashscope"
    asr_base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    asr_api_key: SecretStr = SecretStr("")
    asr_model: str = "qwen-audio-3.1-asr-flash-filetrans"
    asr_timeout_seconds: float = Field(600, gt=0)
    tts_mode: Literal["mock", "cloud"] = "mock"
    tts_provider: str = "dashscope"
    tts_base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    tts_api_key: SecretStr = SecretStr("")
    tts_model: str = "qwen3-tts-flash"
    tts_voice: str = "Cherry"
    tts_format: str = "mp3"
    tts_timeout_seconds: float = 60
    realtime_voice_mode: Literal["disabled", "mock", "cloud"] = "mock"
    realtime_voice_provider: str = "dashscope"
    realtime_voice_ws_url: str = "wss://dashscope.aliyuncs.com/api-ws/v1/realtime"
    realtime_voice_api_key: SecretStr = SecretStr("")
    realtime_voice_model: str = "qwen-audio-3.1-realtime-flash"
    realtime_voice_voice: str = "longanqian_v3.1"
    embedding_mode: str = "disabled"
    embedding_provider: str = "dashscope"
    embedding_base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    embedding_api_key: SecretStr = SecretStr("")
    embedding_model: str = "tongyi-embedding-vision-plus-2026-03-06"
    embedding_dimension: int = 1024
    rerank_mode: str = "disabled"
    rerank_provider: str = "dashscope"
    rerank_base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    rerank_api_key: SecretStr = SecretStr("")
    rerank_model: str = "qwen3.7-text-rerank"
    t1_max_chars: int = Field(100000, gt=0)
    t3_max_context_chars: int = 120000
    max_audio_upload_mb: int = Field(100, gt=0)
    max_audio_duration_seconds: int = Field(3600, gt=0)
    max_doc_upload_mb: int = Field(10, gt=0)
    storage_dir: Path = Path("./storage")

    @model_validator(mode="after")
    def resolve_keys(self):
        shared = self.dashscope_api_key.get_secret_value().strip()
        if shared == "your-dashscope-api-key-here":
            shared = ""
        for service in ("llm", "asr", "tts", "realtime_voice"):
            key = getattr(self, f"{service}_api_key").get_secret_value().strip()
            if not key and getattr(self, f"{service}_provider") == "dashscope":
                key = shared
            setattr(self, f"{service}_api_key", SecretStr(key))
        return self
