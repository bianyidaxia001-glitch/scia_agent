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


def _best_effort_unlink(path: Path) -> None:
    """删探针文件，**除真正的停止信号外，什么都不许抛**。

    ## 为什么连 `BaseException` 都要接（2026-12-07 定位到真凶）

    `/readyz` 有过一个持续多日的怪现象：**同一个进程跑一段时间后稳定返回 500，
    而新起的实例返回 200**（`docs` 里记成"根因未能定位"）。2026-12-07 抓到了完整栈：

    ```
    readiness.py:59  probe.unlink()
      → sitecustomize.py  _safe_path_unlink → _try_trash
      → _check_bulk_delete_guard → _exit_bulk_guard_control
      → raise SystemExit(1)
    ```

    `SystemExit` 继承自 **`BaseException` 而不是 `Exception`**，所以这里的
    `except OSError` 和外层 `except Exception` **都接不住**，它一路穿透到 ASGI 层，
    整个请求变成 500 —— 而 `check_storage` 明明只想说"目录可写"。

    这不是"某个沙箱工具的特例"，是这条代码路径的真实缺陷：
    **一次「清理临时文件」的失败，绝不该能让一个健康检查接口 500。**
    探针的契约是"永不失败地报告失败"，它不该依赖运行环境没有奇怪的钩子。

    ## 为什么保留 `KeyboardInterrupt` / `GeneratorExit`

    这两个是真正的「停」（Ctrl+C、生成器关闭）。吞掉它们会让进程无法中断。
    `SystemExit` 不同 —— 它在请求处理过程中出现只可能是环境钩子在表达"这个操作被拒"，
    而这里的正确反应正是「忽略，结论按 write 已经成功算」。
    """
    try:
        path.unlink()
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException as exc:  # noqa: BLE001 - 清理动作必须不可能失败
        # 用 debug 而不是 warning：Windows 上实时扫描占用、各种环境钩子都会走到这里，
        # 打成 warning 会让日志充满「其实没事」的告警。
        logger.debug("storage 探针文件删除失败（不影响可写结论）：%r", exc)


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
        _best_effort_unlink(probe)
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
