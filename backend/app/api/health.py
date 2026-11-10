"""健康探针：/healthz 存活探针、/readyz 就绪探针，供 Docker / K8s 使用。"""

from fastapi import APIRouter, Response, status

from app.core.cache import check_redis
from app.core.config import get_settings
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
    """检查数据库与 Redis 连通性；任一不可用则返回 503。"""
    checks = {
        "database": check_database(),
        "redis": check_redis(),
    }
    ready = all(checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="ok" if ready else "degraded", checks=checks)
