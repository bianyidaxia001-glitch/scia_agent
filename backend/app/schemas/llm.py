"""大模型 provider 与对比的请求 / 响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class ProviderInfo(BaseModel):
    """一个可切换的模型。

    **刻意不含 base_url 与 api_key**：前端只需要「叫什么、什么模型、算不算钱」。
    把端点回传出去只扩大泄露面，没有任何用处。
    """

    id: str
    label: str
    model: str
    is_local: bool = Field(description="本地部署（无 token 费用），对比表据此标「不花钱」")
    supports_vision: bool = Field(description="能否读图片")
    configured: bool = True


class ProviderListResponse(BaseModel):
    items: list[ProviderInfo]
    can_switch: bool = Field(description="是否真的能切换（>1 个才为 true）")
    has_vision: bool = Field(description="是否有支持图片输入的模型")
    message: str
    how_to_fix: str | None = Field(
        default=None, description="不可用时的修复指引；可用时为 null"
    )


class CompareRequest(BaseModel):
    """多模型对比请求。"""

    prompt: str = Field(min_length=1, max_length=4000, description="要问的问题")
    system: str = Field(
        default="你是科研助手，回答准确、简洁。",
        max_length=2000,
        description="系统提示词",
    )
    provider_ids: list[str] = Field(
        default_factory=list,
        description="要比对的模型 id；为空则比对全部已配置的模型",
    )
    temperature: float = Field(default=0.2, ge=0, le=2)

    @field_validator("prompt")
    @classmethod
    def _strip(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("问题不能为空")
        return text


class CompareItem(BaseModel):
    """一行对比结果。失败也占一行 —— 只显示成功的那边最误导。"""

    provider_id: str
    label: str
    model: str
    is_local: bool
    ok: bool
    latency_ms: int = 0
    # 三个 token 字段允许 None：有的自建端点不返回 usage。
    # 用 0 表示「没花 token」是错误结论，null 才诚实地表示「没测到」。
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    text: str = ""
    error: str = ""
    error_kind: str = Field(
        default="",
        description="not_configured / network / invalid_response；ok=true 时为空",
    )


class CompareResponse(BaseModel):
    items: list[CompareItem]
    any_ok: bool
    message: str
    how_to_fix: str | None = None


# ---------------------------------------------------------------- 提示词配置（S4-1）


class PromptFileInfo(BaseModel):
    """一个模板文件的状态。`exists=false` 时前端要能一眼看出该建哪个文件。"""

    role: str
    file: str
    exists: bool
    chars: int = 0
    updated_at: str | None = Field(default=None, description="文件 mtime（UTC ISO）")


class PromptOverrideInfo(BaseModel):
    """按模型覆写的文件（`{task}.{role}.{model}.md`）。"""

    role: str
    model: str
    file: str
    chars: int


class PromptTaskInfo(BaseModel):
    task: str
    label: str
    version: str
    files: list[PromptFileInfo]
    overrides: list[PromptOverrideInfo] = Field(default_factory=list)


class PromptListResponse(BaseModel):
    items: list[PromptTaskInfo]
    directory: str = Field(description="模板目录绝对路径，方便直接去改文件")
    message: str


class PromptVariant(BaseModel):
    """一套待对比的提示词。"""

    label: str = Field(min_length=1, max_length=40, description="这一套叫什么（如 A / B / 旧版）")
    system: str = Field(min_length=1, max_length=20000, description="system 提示词正文")

    @field_validator("label", "system")
    @classmethod
    def _strip(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("不能为空")
        return text


class ComparePromptsRequest(BaseModel):
    """同一模型下对比两套提示词。"""

    task: str = Field(default="qa", description="任务名，仅用于记录与展示")
    prompt: str = Field(min_length=1, max_length=4000, description="同一道用户问题")
    variants: list[PromptVariant] = Field(min_length=2, max_length=2)
    provider_id: str | None = Field(default=None, description="固定用哪个模型；为空取第一个")
    temperature: float = Field(default=0.0, ge=0, le=2)

    @field_validator("prompt")
    @classmethod
    def _strip_prompt(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("问题不能为空")
        return text


class PromptVariantResult(BaseModel):
    label: str
    chars: int = Field(description="提示词字数，顺手给个「改了多长」的量化")
    ok: bool
    latency_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    text: str = ""
    error: str = ""
    error_kind: str = ""


class ComparePromptsResponse(BaseModel):
    task: str
    provider_id: str = ""
    model: str = ""
    items: list[PromptVariantResult]
    any_ok: bool
    message: str
    how_to_fix: str | None = None


class PromptDetailResponse(BaseModel):
    """某个任务的模板正文（供对比页直接载入）。"""

    task: str
    label: str
    version: str
    system: str
    user: str


class PromptReloadResponse(BaseModel):
    cleared: int
    message: str
