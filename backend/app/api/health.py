"""健康探针：/healthz 存活探针、/readyz 就绪探针，供 Docker / K8s 使用。"""

from fastapi import APIRouter, Response, status

from app.core.cache import check_redis, redis_enabled
from app.core.config import get_settings
from app.core.readiness import check_llm_configured, check_storage
from app.db.session import check_database
from app.schemas.health import HealthResponse, ReadinessResponse

router = APIRouter(tags=["健康检查"])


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


@router.get("/readyz", response_model=ReadinessResponse, summary="就绪探针")
def readyz(response: Response) -> ReadinessResponse:
    """检查数据库、Redis、文件存储可写、模型 Key 是否配置。

    2026-11-22 补后两项：数据库正常但「上传会失败」「生成类功能全报错」这两种
    「一半能用」的状态，原来探针看不出来。注意 `llm_key` 为 false 时
    **整体仍按就绪处理降级**（浏览已有数据不受影响，不该让容器重启或让演示中断）——
    所以只在 database / redis / storage 任一不可用时返回 503。
    """
    enabled = redis_enabled()
    checks = {
        "database": check_database(),
        # 未启用时 check_redis 返回 True，同时用 redis_enabled 标明「是真通了还是没启用」
        "redis": check_redis(),
        "redis_enabled": enabled,
        "storage": check_storage(),
        "llm_key": check_llm_configured(),
    }
    hard_ready = checks["database"] and checks["redis"] and checks["storage"]
    if not hard_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="ok" if hard_ready else "degraded", checks=checks)
