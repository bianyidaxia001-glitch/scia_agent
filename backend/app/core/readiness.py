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

from app.core.config import get_settings

logger = logging.getLogger(__name__)


#: 探针写盘用的固定文件名。
#:
#: ## 为什么不用 `tempfile.mkstemp`（2026-11-27 交付前实测）
#:
#: 原实现是 `mkstemp` 建一个随机名再 `unlink`。在 Windows 上实测到两个问题：
#:
#: 1. **删不掉就积压**：`Path(name).unlink()` 抛 `PermissionError`（刚关闭的文件
#:    被实时扫描器短暂持有），异常被外层 `except` 吞掉、返回 False，但文件留下了。
#:    一次密集探针（1 分钟内 14 次）就在 `backend/storage/` 里留下 14 个空文件 ——
#:    那是**业务数据目录**，甲方打开文件夹会看到一堆 `.readyz-xxxxxxxx`。
#: 2. **误报不可写**：删除失败 → 返回 False → `/readyz` 报 `storage: false`，
#:    而目录明明是好的。演示现场健康检查忽红忽绿，排查方向直接被带偏。
#:
#: 固定文件名 + 覆写解决了这两点：文件永远只有一个，删不掉也不新增；
#: 「能写进去」这个结论由 write 决定，与 unlink 无关。
_PROBE_NAME = ".readyz-probe"


def check_storage() -> bool:
    """storage 目录可写：真写一个文件再删掉。

    只判 `os.access(W_OK)` 不够 —— 只读挂载、磁盘满、目录被占都能通过权限位检查，
    真正写一次才知道。写失败不抛异常，探针要吞掉。

    **判定口径**：`write` 成功即可写。后续 `unlink` 失败只记 debug、不改变结论 ——
    写已经证明目录可写，删不掉是另一个问题（且用固定名不会因此积压文件）。
    """
    try:
        settings = get_settings()
        # 用 storage_dir_path 而不是 STORAGE_DIR：后者是相对路径（./storage），
        # 相对谁取决于启动目录；这个属性按 backend/ 解析成绝对路径。
        root = settings.storage_dir_path
        root.mkdir(parents=True, exist_ok=True)
        probe = root / _PROBE_NAME
        probe.write_bytes(b"ok")
        try:
            probe.unlink()
        except OSError as exc:
            # 删不掉不算不可写：写成功了，目录就是可写的。
            # 用 debug 而不是 warning —— 这条会在 Windows 上偶尔出现，
            # 打成 warning 会让日志里充满「其实没事」的告警。
            logger.debug("storage 探针文件删除失败（不影响可写结论）：%s", exc)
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
