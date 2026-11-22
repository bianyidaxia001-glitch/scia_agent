"""就绪探针的两项补充检查（2026-11-22 新增）。

`check_database` 在 `app/db/session.py`，`check_redis` 在 `app/core/cache.py` ——
这里补两项「数据库正常但功能其实不可用」的情况：

1. **文件存储不可写**：数据库能读，但上传 PDF 会失败。演示现场最常见的坑是
   目录被迁移过、或磁盘满了，而 `/readyz` 显示一切正常。
2. **模型 Key 未配置**：所有需要实时生成的功能（问答、翻译、IDEA）都会报错，
   但浏览已有数据完全正常 —— 这种「一半能用」的状态最容易被当成故障排查半天。

两项都只返回布尔值，**不返回 Key 本身**（响应体可能被前端展示或日志记录）。
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def check_storage() -> bool:
    """storage 目录可写：真写一个临时文件再删掉。

    只判 `os.access(W_OK)` 不够 —— 只读挂载、磁盘满、目录被占都能通过权限位检查，
    真正写一次才知道。写失败不抛异常，探针要吞掉。
    """
    try:
        settings = get_settings()
        # 用 storage_dir_path 而不是 STORAGE_DIR：后者是相对路径（./storage），
        # 相对谁取决于启动目录；这个属性按 backend/ 解析成绝对路径。
        root = settings.storage_dir_path
        root.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=root, prefix=".readyz-")
        os.close(fd)
        Path(name).unlink()
        return True
    except Exception as exc:  # noqa: BLE001 - 探针必须吞掉所有异常
        logger.warning("storage 健康检查失败：%s", exc)
        return False


def check_llm_configured() -> bool:
    """是否配了可用的模型 Key。

    不探测连通性（那要发真实请求、按次计费，且会拖慢探针）——
    只回答「配置层面能不能用」。真实连通性用 `GET /api/v1/llm/health`。
    """
    try:
        settings = get_settings()
        key = (getattr(settings, "LLM_API_KEY", "") or "").strip()
        # 明确没配或还是模板里的占位值，都算未配置
        if not key or key.lower().startswith(("sk-your", "your-", "changeme", "none")):
            return False
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("模型 Key 检查失败：%s", exc)
        return False
