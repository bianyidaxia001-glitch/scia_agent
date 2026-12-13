"""8 条主流程走查的共用底座：登录、HTTP、上下文、断言。

## 为什么要框架而不是 8 个零散脚本

2026-12-12 的教训：一个「删目录」的动作留下 4 类尾巴，全都没被发现。
同一类问题在走查里更严重 —— 如果 8 条流程各写一份 HTTP 调用，
下次改接口就要改 8 处，而**漏改的那一处不会报错，只会永远"通过"**。

所以：调用只有一份（`ctx.api`），断言只有一份（`ctx.check`），
流程只描述「这一步做什么、怎么算成功」。

## 上下文能传递什么

8 条流程天然是下游吃上游：

    导入 →（doc_id）→ 检索 → 精读 → 摘录 →（note_id）
                                        → 选题 →（topic_plan_id）→ 实验 →（record_id）
                                                                  → 综述 →（review_id）→ PPT

`ctx.data` 就是这个传递带。每个流程声明自己 `NEEDS` 哪些键，
缺了就跑不了 —— 但**不是失败**，是「跳过（上游未产出）」，
因为用户也可能从库里已有文献直接开始，不一定每次从导入起步。
"""

from __future__ import annotations

import json
import mimetypes
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path

# 本机有代理（7890），urllib 默认会读环境变量里的代理去连本地 8000，行为不稳定。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
UA = "Mozilla/5.0 (compatible; SCIA-walkthrough/1.0)"

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)

DEFAULT_BASE = "http://127.0.0.1:8000/api/v1"
ADMIN_EMAIL = "admin@imut.edu.cn"
ADMIN_PASSWORD = "Scia2026demo"

#: 单次请求超时。选题/综述/PPT 要调 LLM，实测 30–60 秒；给到 300 秒留余量。
DEFAULT_TIMEOUT = 300


class StepFailed(Exception):
    """某一步失败。带 step 说明卡在哪，runner 直接打印这条。"""

    def __init__(self, step: str, reason: str, detail: str = "") -> None:
        super().__init__(f"{step}: {reason}")
        self.step = step
        self.reason = reason
        self.detail = detail


class Skipped(Exception):
    """缺上游数据，本流程跳过（不是失败）。"""


@dataclass
class Ctx:
    base: str = DEFAULT_BASE
    token: str = ""
    dry_run: bool = False
    #: 跨流程传参
    data: dict = field(default_factory=dict)
    #: 本次创建的实体 id，按资源类型分组，供收尾清理
    created: dict[str, list[str]] = field(default_factory=dict)
    #: 每一步的耗时与结果，写进报告
    steps: list[dict] = field(default_factory=list)
    #: 本次运行的标记，写进 tag / 标题里，便于只清自己的数据
    run_tag: str = ""

    # ------------------------------------------------------------ HTTP

    def api(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        expect: int | tuple[int, ...] = (200, 201),
        timeout: int = DEFAULT_TIMEOUT,
        step: str = "",
    ):
        """统一调用。失败抛 StepFailed，带 HTTP 码与后端返回的 code/message。

        **中文路径参数必须转义** —— `http.client.putrequest()` 会 `encode('ascii')`，
        直接传 `?subject=会计` 抛 UnicodeEncodeError（2026-12-12 在导入脚本上踩过）。
        """
        safe = urllib.parse.quote(path, safe="/?=&%:")
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(
            self.base + safe,
            data=data,
            method=method,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Accept": "application/json",
                **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
            },
        )
        t0 = time.perf_counter()
        try:
            with _OPENER.open(req, timeout=timeout) as resp:
                raw = resp.read()
                status = resp.status
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(payload)
                code = parsed.get("code") or ""
                msg = parsed.get("message") or ""
                detail = parsed.get("detail")
                detail_s = json.dumps(detail, ensure_ascii=False)[:300] if detail else ""
            except json.JSONDecodeError:
                code, msg, detail_s = "", payload[:200], ""
            if status_allowed(exc.code, expect):
                return {}
            raise StepFailed(
                step or f"{method} {path}",
                f"HTTP {exc.code} {code} {msg}".strip(),
                detail_s,
            ) from exc
        except Exception as exc:  # noqa: BLE001 - 网络层错误统一成 StepFailed
            raise StepFailed(
                step or f"{method} {path}", f"{type(exc).__name__}: {exc}"
            ) from exc

        elapsed = time.perf_counter() - t0
        self.steps.append(
            {"step": step or f"{method} {path}", "ms": round(elapsed * 1000), "status": status}
        )
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            # 二进制响应（PDF / pptx / docx）由调用方走 download()，不该走到这里
            return {"_raw_bytes": len(raw)}

    def download(self, path: str, *, step: str = "") -> tuple[bytes, str]:
        """取二进制（PDF / pptx / docx）。返回 (内容, content-type)。"""
        safe = urllib.parse.quote(path, safe="/?=&%:")
        req = urllib.request.Request(
            self.base + safe,
            headers={"User-Agent": UA,
                     **({"Authorization": f"Bearer {self.token}"} if self.token else {})},
        )
        t0 = time.perf_counter()
        try:
            with _OPENER.open(req, timeout=DEFAULT_TIMEOUT) as resp:
                body = resp.read()
                ctype = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            raise StepFailed(
                step or f"GET {path}", f"HTTP {exc.code}", exc.read().decode("utf-8", "replace")[:200]
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise StepFailed(step or f"GET {path}", f"{type(exc).__name__}: {exc}") from exc
        self.steps.append(
            {"step": step or f"GET {path}", "ms": round((time.perf_counter() - t0) * 1000),
             "status": 200}
        )
        return body, ctype

    def upload(self, path: str, file_path: Path, *, step: str = "") -> dict:
        """multipart 上传。urllib 没有现成的，手搓 boundary。"""
        boundary = "----SCIA" + uuid.uuid4().hex
        ctype = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{file_path.name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n"
        ).encode() + file_path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        safe = urllib.parse.quote(path, safe="/?=&%:")
        req = urllib.request.Request(
            self.base + safe, data=body, method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                     "Accept": "application/json",
                     **({"Authorization": f"Bearer {self.token}"} if self.token else {})},
        )
        t0 = time.perf_counter()
        try:
            with _OPENER.open(req, timeout=DEFAULT_TIMEOUT) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8", errors="replace")
            raise StepFailed(step or f"UPLOAD {path}", f"HTTP {exc.code}", payload[:300]) from exc
        except Exception as exc:  # noqa: BLE001
            raise StepFailed(step or f"UPLOAD {path}", f"{type(exc).__name__}: {exc}") from exc
        self.steps.append(
            {"step": step or f"UPLOAD {path}", "ms": round((time.perf_counter() - t0) * 1000),
             "status": 200}
        )
        return json.loads(raw.decode("utf-8")) if raw else {}

    # ------------------------------------------------------------ 断言

    def check(self, condition: bool, step: str, reason: str) -> None:
        if not condition:
            raise StepFailed(step, reason)

    def check_not_empty(self, value, step: str, what: str) -> None:
        """对「有内容」做统一判定：None / 空串 / 空列表 / 空字典都算没内容。

        单独抽出来是因为它反复出现，而写成 `if not x` 时，
        `x = {"items": []}` 会被判成"有内容" —— 这类假通过比失败更危险。
        """
        if value is None:
            raise StepFailed(step, f"{what}为空（None）")
        if isinstance(value, str) and not value.strip():
            raise StepFailed(step, f"{what}为空字符串")
        if isinstance(value, (list, tuple, dict)) and len(value) == 0:
            raise StepFailed(step, f"{what}为空{type(value).__name__}")

    # ------------------------------------------------------------ 记账

    def remember(self, kind: str, obj_id: str) -> None:
        """记下本次创建的资源，收尾清理时按这个列表删。"""
        self.created.setdefault(kind, []).append(obj_id)
        self.data[f"{kind}_id"] = obj_id


def status_allowed(status: int, expect: int | tuple[int, ...]) -> bool:
    if isinstance(expect, int):
        return status == expect
    return status in expect


def login(ctx: Ctx) -> None:
    r = ctx.api(
        "POST", "/auth/login",
        {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
        expect=200, step="登录",
    )
    token = r.get("access_token")
    ctx.check_not_empty(token, "登录", "access_token")
    ctx.token = token


def now_tag() -> str:
    return "e2e-" + time.strftime("%m%d%H%M%S")


def wait_job(ctx: "Ctx", job_id: str, *, timeout: float = 300, step: str = "等待任务") -> dict:
    """轮询 `GET /jobs/{id}` 直到终态。

    ## 为什么要判三种终态而不是"等到不再 running"

    任务的终态有三个：`succeeded` / `failed` / `cancelled`。
    只判 running 会漏掉后两种 —— 任务失败了也"不再 running"，
    于是走查会以为成功，并继续去读一个不存在的产物，报出与真实原因无关的错误。

    ## 为什么至少要求看到一次非空 stage/progress

    实测长任务会先返回 `status=running` 且 `stage=null`（还没进第一段）。
    这时如果任务已经挂了但状态没更新，轮询会空转到超时 ——
    把"一次都还没开始"和"卡在中间"区分开，报错才指得准。
    """
    deadline = time.time() + timeout
    last: dict = {}
    saw_progress = False
    while time.time() < deadline:
        last = ctx.api("GET", f"/jobs/{job_id}", expect=200, step=f"{step}（轮询）")
        status = (last.get("status") or "").lower()
        if last.get("stage") or (last.get("progress_total") or 0) > 0:
            saw_progress = True
        if status in ("succeeded", "success", "done", "finished"):
            return last
        if status in ("failed", "error"):
            raise StepFailed(
                step,
                f"任务失败：{last.get('error_code') or ''} {last.get('error') or ''}".strip(),
                f"job={job_id} stage={last.get('stage')}",
            )
        if status in ("cancelled", "canceled"):
            raise StepFailed(step, f"任务被取消（job {job_id[:8]}）")
        time.sleep(2)

    raise StepFailed(
        step,
        f"任务超时（{timeout:.0f}s）。最后状态={last.get('status')} "
        f"stage={last.get('stage')} progress={last.get('progress_current')}/{last.get('progress_total')}",
        "" if saw_progress else "轮询期间从未看到 stage 或 progress —— 任务可能根本没启动",
    )
