"""按用户的调用配额（M3-2）：检索 / 导入 / 生成三类，超限返回 429。

## 为什么需要它

现有唯一的限流是**登录**（`login_guard`，按失败次数）。而真正会烧钱、会打挂服务的是：

| 类别 | 为什么危险 |
|---|---|
| 导入 | 一次最多 200 条，每条都要切分块 → 一个脚本能把 CPU 打满 |
| 检索 | 每次都要查分块表 + 可能调 LLM 做跨语言扩展 |
| 生成 | 选题/综述/PPT 每篇都是一次或多次 LLM 调用（配额可报销 ≠ 可以无限跑） |

演示时没人会刷，但「卖给第二所学校」之后会用的人变多，且总有人写脚本。

## 为什么用中间件，而不是给每个接口加依赖

给接口加 `Depends(check_quota(...))` 的问题不是麻烦，是**会漏**：
新增一个生成接口时忘了加，它就成了唯一不受限的入口，而且**不会报错**。

所以这里用中间件 + 一张**显式路径表**，并在启动时校验表里的每条路径都真的
在 openapi 里存在（`_verify_paths_exist`）。改路径忘了改这张表，启动就报错，
而不是静默失效 —— 这与 `verify:routes` 是同一条思路。

## 为什么存在进程内（内存），不用数据库

- 单进程部署（`uvicorn` 默认 1 worker），内存计数是准确的
- 上数据库意味着每次请求多一次写入，而限流的目的恰恰是**保护**数据库
- 项目里有 redis 依赖但演示环境不启它

**已知限制**：多 worker / 多实例部署时，每个进程各算各的，实际配额是配置值 × 进程数。
真要上线多实例，把 `_BUCKETS` 换成 Redis 的滑动窗口即可 —— 接口不用改（都在 `check()` 里）。
这条已记进 `已知限制.md`。

## 为什么管理员豁免

超管要能跑评测、批量导入、重建图谱。把它们和普通用户放在同一个配额里，
运维第一件事就是把自己的额度用完。

**但校管不豁免** —— 校管是客户侧的人，它和学生的区别是权限，不是额度。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.user import User
from app.services.org_scope import is_super_admin

logger = logging.getLogger(__name__)

#: 配额类别
KIND_SEARCH = "search"
KIND_IMPORT = "import"
KIND_GENERATE = "generate"

#: 路径 → 类别。**前缀匹配**，长的优先（见 `classify`）。
#:
#: 每条都要真的存在于 openapi 里，`_verify_paths_exist` 在启动时核对。
#: 新增生成类接口时**必须**加到这里，否则它不受限 —— 这是本模块唯一的维护约定。
PATH_RULES: tuple[tuple[str, str], ...] = (
    # ---- 检索 ----
    ("/rag/search", KIND_SEARCH),
    # QA 的真实路径是 /qa/sessions/{id}/ask（不是 /qa/ask）。
    # 第一版写成 /qa/ask，启动自检报了「匹配不到」—— 这正是自检存在的意义：
    # 写成不存在的路径不会报错，只会让这个入口不受限。
    ("/qa/sessions/", KIND_SEARCH),
    ("/search/keyword-groups", KIND_SEARCH),
    ("/search/hits/import", KIND_IMPORT),
    ("/library/citation-expand", KIND_SEARCH),
    # ---- 导入 ----
    ("/library/documents/import", KIND_IMPORT),
    ("/library/documents/upload", KIND_IMPORT),
    ("/library/documents/", KIND_IMPORT),  # 含 /fulltext /ocr /attachments /merge
    # ---- 生成（LLM 调用）----
    ("/topics/plan", KIND_GENERATE),
    ("/reviews", KIND_GENERATE),
    ("/ideas", KIND_GENERATE),
    ("/achievements/ppt/", KIND_GENERATE),
    ("/agents/run", KIND_GENERATE),
    ("/briefs/generate", KIND_GENERATE),
)

#: 方法豁免：GET/HEAD 一律不限额。
#:
#: 理由：配额的目的保护的是「写 + 花钱」，而读接口本来就有可见性过滤兜着。
#: 把所有 GET 也限住会让「翻页看文献」这种正常操作莫名 429，用户体验极差，
#: 收益却接近于零（GET 不调模型、不写库）。
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

def _rel_path(path: str) -> str:
    """剥掉 `/api/v1` 前缀，返回「路由内路径」。

    ## 为什么要剥，而不是让规则表带前缀

    2026-12-13 第一版就是把规则写成 `/rag/search`（不带前缀），
    而 `request.url.path` 是 `/api/v1/rag/search` —— **14 条规则全部匹配不到**，
    整套配额静默失效。启动自检当场报了 warning（这就是它的用处）。

    剥前缀而不是给规则表加前缀，是因为 `API_V1_PREFIX` 是可配的：
    写死在规则表里，改前缀就要改 14 行；剥前缀只需改这里一处。
    """
    from app.core.config import get_settings  # noqa: PLC0415

    prefix = get_settings().API_V1_PREFIX.rstrip("/")
    if prefix and path.startswith(prefix):
        return path[len(prefix):] or "/"
    return path


#: 内部路径前缀，不参与配额（健康检查、文档、静态）
_EXEMPT_PREFIXES = ("/healthz", "/readyz", "/docs", "/redoc", "/openapi.json", "/static", "/assets")


@dataclass(frozen=True)
class Quota:
    """一条配额：`limit` 次 / `window` 秒。"""

    limit: int
    window: int

    @property
    def what_human(self) -> str:
        """人读的窗口长度。写在 429 文案里，别让用户看到「3600 秒」。"""
        return "分钟" if self.window == 60 else f"{self.window // 60} 分钟"


def quota_for(kind: str) -> Quota | None:
    """读配置。`limit <= 0` 表示该类不限（测试与演示可关掉）。"""
    s = get_settings()
    table = {
        KIND_SEARCH: Quota(s.QUOTA_SEARCH_PER_MINUTE, 60),
        KIND_IMPORT: Quota(s.QUOTA_IMPORT_PER_HOUR, 3600),
        KIND_GENERATE: Quota(s.QUOTA_GENERATE_PER_HOUR, 3600),
    }
    q = table.get(kind)
    if q is None or q.limit <= 0:
        return None
    return q


#: (user_id, kind) → 该窗口内的调用时间戳。用 deque 因为只需要「从头剔过期」。
_BUCKETS: dict[tuple[str, str], deque[float]] = {}
_LOCK = threading.Lock()
_MAX_BUCKETS = 20_000


def classify(path: str, method: str) -> str | None:
    """路径 + 方法 → 配额类别。`None` = 不限。

    前缀匹配，且**取最长命中的规则** —— 否则 `/library/documents/import`
    会被更短的 `/library/documents/` 抢走（两者都归 import，暂时无害，
    但将来若细分就会出错）。
    """
    if method.upper() not in _MUTATING_METHODS:
        return None
    if any(path.startswith(p) for p in _EXEMPT_PREFIXES):
        return None

    # 规则表写的是「路由内路径」（不带 /api/v1），这里先剥掉再比
    rel = _rel_path(path)

    best: tuple[int, str] | None = None
    for prefix, kind in PATH_RULES:
        if rel.startswith(prefix):
            if best is None or len(prefix) > best[0]:
                best = (len(prefix), kind)
    return best[1] if best else None


def check(user: User, kind: str) -> None:
    """计数 + 超限判断。超限抛 429（带 `Retry-After`）。

    ## 为什么先计数再判断

    如果先判断「已达上限就拒绝，不计数」，那么被拒的请求不会延长窗口，
    用户在窗口末尾被拒一次之后立刻就能再用 —— 限流形同虚设。
    先计数可以让「持续刷」一直被推到窗口之外。
    """
    q = quota_for(kind)
    if q is None:
        return
    if is_super_admin(user):
        return

    now = time.monotonic()
    key = (str(user.id), kind)
    with _LOCK:
        bucket = _BUCKETS.get(key)
        if bucket is None:
            if len(_BUCKETS) >= _MAX_BUCKETS:
                # 不做 LRU：只在超限时整体清一次。单机用户量远小于这个数。
                _BUCKETS.clear()
                logger.warning("配额桶超过 %d 个，已整体清空", _MAX_BUCKETS)
            bucket = deque()
            _BUCKETS[key] = bucket

        cutoff = now - q.window
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        bucket.append(now)
        used = len(bucket)
        # 最早一次调用滑出窗口的时刻 = 解锁时刻。**必须在锁内取** ——
        # deque 本身是线程安全的，但「取 bucket[0] 再算差值」这两步之间
        # 别的线程可能已经 popleft 过，算出来的 retry 会比实际大。
        oldest = bucket[0]
        retry = max(1, int(q.window - (now - oldest)) + 1)

    # ⚠️ 这个判断必须在 `with _LOCK` **外面**，而且**不能漏**。
    # 2026-12-13 挪 retry 计算时把这一行删掉了，导致每次调用都无条件抛 429 ——
    # 测试立刻抓到（「limit=2，第二次调用就报错」）。
    # 教训：重构一段代码时，`if` 判断的位置和存在性比变量搬家更容易丢。
    if used <= q.limit:
        return

    label = {KIND_SEARCH: "检索", KIND_IMPORT: "导入", KIND_GENERATE: "生成"}.get(kind, kind)
    raise ApiError(
            429,
            "QUOTA_EXCEEDED",
            f"{label}操作过于频繁（{q.limit} 次/{q.what_human}），请 {retry} 秒后再试",
            detail={"kind": kind, "limit": q.limit, "window_seconds": q.window,
                    "retry_after_seconds": retry},
            headers={"Retry-After": str(retry)},
        )


def reset() -> None:
    """清空所有计数。测试用 —— 每个用例之间必须清，否则会互相影响。"""
    with _LOCK:
        _BUCKETS.clear()


def snapshot() -> dict[str, int]:
    """当前各桶的用量。管理端排障 / 测试断言用。"""
    with _LOCK:
        return {f"{k[0][:8]}:{k[1]}": len(v) for k, v in _BUCKETS.items()}


def _verify_paths_exist(app_paths: set[str]) -> list[str]:
    """核对 `PATH_RULES` 里的前缀是否都能匹配到真实路径。

    由 `main.py` 在启动时调用；返回「一条都没匹配到」的规则（这些大概率是
    改路径后忘了同步的）。**不抛异常**，只返回出来打 warning ——
    一条规则失效不该让服务起不来，但要让人看见。
    """
    rel_paths = {_rel_path(p) for p in app_paths}
    dead: list[str] = []
    for prefix, _kind in PATH_RULES:
        if not any(p.startswith(prefix) for p in rel_paths):
            dead.append(prefix)
    return dead
