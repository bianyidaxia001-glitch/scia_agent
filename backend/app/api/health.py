"""健康探针：/healthz 存活探针、/readyz 就绪探针，供 Docker / K8s 使用。"""

import logging
from collections.abc import Callable

import jwt
from fastapi import APIRouter, Request, Response, status

from app.core.cache import check_redis, redis_enabled
from app.core.config import get_settings
from app.core.readiness import check_llm_configured, check_storage
from app.core.security import decode_access_token
from app.db.session import check_database
from app.schemas.health import HealthResponse, ReadinessResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["健康检查"])


def _probe(name: str, fn: Callable[[], bool]) -> bool:
    """跑一项检查，**保证返回 bool、保证不抛**。

    ## 为什么还要包一层（各 check 函数已经自己吞异常了）

    2026-11-27 交付前体检实测到：一个跑了 40 分钟的进程，`/readyz` 稳定返回
    **500**，而同一份代码新起的实例返回 200，业务接口（登录/文献库/搜索/查重）
    全部正常。当时**根因未能定位**（stderr 已随进程销毁）—— 但那次的判断是对的：

    **探针一旦抛异常，监控看到的是 500「代码坏了」，而不是 503「依赖不可用」**——
    这两件事的处置方式完全不同。探针是整个系统里唯一必须"永不失败地报告失败"
    的接口，它不该依赖自身没有 bug。

    **2026-12-07 真凶抓到了**（详见 `readiness.py::_best_effort_unlink`）：
    `check_storage` 删探针文件时，环境的沙箱钩子在 `Path.unlink` 里
    `raise SystemExit(1)`，而 `SystemExit` 是 **`BaseException`** 的子类 ——
    当初这一层只写了 `except Exception`，接不住，于是穿透成 500。
    所以本函数的兜底在 2026-12-07 从 `Exception` 抬到了 `BaseException`。

    各 check 内部吞异常是为了给出正确的布尔值；这一层是防止**函数本身**出问题
    （签名变了、返回了非 bool、内部有未覆盖的分支），是双保险而不是重复。

    ## 2026-12-07：`except Exception` 不够，必须到 `BaseException`

    上面那段写着「探针必须永不失败地报告失败」，但实现只接了 `Exception` ——
    而实际把 `/readyz` 打成 500 的，是一个 **`SystemExit`**（它在沙箱垫片里
    被用来表达「这次删除被批量守卫拒绝」），`SystemExit` 是 `BaseException`
    的子类，`except Exception` 接不住，于是它穿透整个接口。

    症状极具误导性：**同一进程跑一段时间后稳定 500，新起的实例 200**
    （见 `readiness.py::_best_effort_unlink` 里记录的完整栈）。

    只放行两个真正的「停」信号：`KeyboardInterrupt`（Ctrl+C）与
    `GeneratorExit`（生成器关闭）。吞掉它们会让进程无法中断，那是另一类事故。
    """
    try:
        return bool(fn())
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException as exc:  # noqa: BLE001 - 探针的兜底必须到 BaseException
        logger.warning("就绪探针 %s 执行异常：%r", name, exc)
        return False


@router.get("/healthz", response_model=HealthResponse, summary="存活探针")
def healthz() -> HealthResponse:
    """仅反映进程存活，不依赖任何外部组件。"""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        app=settings.APP_NAME,
        version=settings.APP_VERSION,
        env=settings.ENV,
    )


def _caller_has_valid_token(request: Request) -> bool:
    """请求是否带了一个验签通过的登录令牌（只验签，不查库）。

    为什么只验签不查库：`/readyz` 是给负载均衡 / 容器探针用的，数据库不可用时
    它照样要能答（503）。在这里查库验证用户会多出一条「DB 挂了 → 探针自己 500」的路径。
    """
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return False
    try:
        payload = decode_access_token(token.strip())
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return False
    return payload.get("typ") == "access" and bool(payload.get("sub"))


@router.get("/readyz", response_model=ReadinessResponse, summary="就绪探针")
def readyz(response: Response, request: Request) -> ReadinessResponse:
    """检查数据库、Redis、文件存储可写、模型 Key 是否配置。

    2026-11-22 补后两项：数据库正常但「上传会失败」「生成类功能全报错」这两种
    「一半能用」的状态，原来探针看不出来。注意 `llm_key` 为 false 时
    **整体仍按就绪处理降级**（浏览已有数据不受影响，不该让容器重启或让演示中断）——
    所以只在 database / redis / storage 任一不可用时返回 503。

    ## 2026-12-21（全面检查 P3-6）：`llm_key` 只对登录用户返回

    `llm_key` 会告诉未登录者「这台机器有没有配模型」，故从公开探针里拆出去：
    只有带着**验签通过的登录令牌**（前端登录后的首页）才返回它。
    匿名探针（docker HEALTHCHECK / k8s / check-all）拿到的 checks 是
    `database / redis / redis_enabled / storage` 四项，健康判定不受影响
    （`hard_ready` 本来就不看 `llm_key`）。
    """
    enabled = _probe("redis_enabled", redis_enabled)
    checks = {
        "database": _probe("database", check_database),
        # 未启用时 check_redis 返回 True，同时用 redis_enabled 标明「是真通了还是没启用」
        "redis": _probe("redis", check_redis),
        "redis_enabled": enabled,
        "storage": _probe("storage", check_storage),
    }
    if _caller_has_valid_token(request):
        checks["llm_key"] = _probe("llm_key", check_llm_configured)
    hard_ready = checks["database"] and checks["redis"] and checks["storage"]
    if not hard_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="ok" if hard_ready else "degraded", checks=checks)
