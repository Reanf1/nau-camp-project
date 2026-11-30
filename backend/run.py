"""统一启动入口。

所有日志（业务 + 访问 + 错误）只写 `logs/backend.log` 一个文件，
不额外产生 stdout/stderr 重定向文件。

用法：
    python run.py                 # 后台/生产：只写文件
    python run.py --console       # 本地开发：同时打印到控制台
    python run.py --reload        # 热重载
    python run.py --port 8001     # 指定端口
"""

from __future__ import annotations

import argparse
import sys
import traceback
from datetime import datetime
from pathlib import Path

# 后端根目录（backend/），日志固定落在 <项目根>/logs/backend.log
_BACKEND_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _BACKEND_DIR.parent
_LOG_FILE = _PROJECT_ROOT / "logs" / "backend.log"

sys.path.insert(0, str(_BACKEND_DIR))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="会议纪要智能生成系统 - 后端")
    parser.add_argument("--host", help="覆盖配置中的监听地址")
    parser.add_argument("--port", type=int, help="覆盖配置中的监听端口")
    parser.add_argument("--reload", action="store_true", help="代码变更自动重载")
    parser.add_argument(
        "--console", action="store_true", help="同时输出到控制台（默认仅终端交互时开启）"
    )
    parser.add_argument("--log-level", help="覆盖配置中的日志级别")
    return parser.parse_args()


def _emergency_log() -> None:
    """日志系统本身没起来时（如 import 失败），把堆栈直接写进日志文件。"""
    try:
        _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with _LOG_FILE.open("a", encoding="utf-8") as fp:
            fp.write(f"\n{'=' * 70}\n")
            fp.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} | CRITICAL | 启动失败\n")
            fp.write(traceback.format_exc())
            fp.write(f"{'=' * 70}\n")
    except Exception:  # noqa: BLE001  兜底失败就只能放弃
        pass


def main() -> None:
    args = parse_args()

    try:
        import uvicorn

        from app.core.config import Settings
        from app.core.logging import LOG_FILE, setup_logging, uvicorn_log_config

        # 后台运行时 stdout 已丢弃，再打控制台没有意义
        console = args.console or sys.stdout.isatty()
        config = Settings()
        level = args.log_level or config.log_level
        setup_logging(console=console, level=level)

        # uvicorn 更名后的属性名保持一致（reload 会开子进程，需显式传 log_config）
        run_kwargs = {
            "host": args.host or config.app_host,
            "port": args.port if args.port is not None else config.app_port,
            "log_config": uvicorn_log_config(),
            "access_log": False,  # 访问日志由 app/main.py 中间件记录（带 trace_id）
            "log_level": level,
        }
        if args.reload:
            run_kwargs.update(
                reload=True,
                reload_dirs=[str(_BACKEND_DIR / "app")],
            )
        uvicorn.run("app.main:app", **run_kwargs)

        print(f"日志文件: {LOG_FILE}")
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001  包括 KeyboardInterrupt 之外的启动期错误
        _emergency_log()
        raise


if __name__ == "__main__":
    main()
