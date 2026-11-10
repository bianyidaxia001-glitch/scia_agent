"""健康探针响应模型。"""

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """存活探针响应。"""

    status: str = Field(description="存活状态，固定为 ok")
    app: str = Field(description="应用名称")
    version: str = Field(description="应用版本")
    env: str = Field(description="运行环境：dev / test / prod")


class ReadinessResponse(BaseModel):
    """就绪探针响应。"""

    status: str = Field(description="就绪状态：ok 表示依赖全部可用，degraded 表示存在不可用依赖")
    checks: dict[str, bool] = Field(description="各依赖的健康检查结果")
