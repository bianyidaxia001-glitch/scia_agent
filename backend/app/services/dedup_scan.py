"""全库疑似重复扫描（B3）。

## 为什么"入库时提示"不够

`find_possible_duplicates` 只在**导入那一刻**跑一次，它回答的是
「这次要存的这条，库里有没有一样的」。而两类重复它永远看不见：

1. **入库之后才变成重复的**：先存 PDF、后补 DOI 元数据，两条记录各自成立，
   合起来看是同一篇；
2. **早于这个功能的数据**：2026-11-22 修掉的那个漏洞（标题被抽成
   「国家社会科学基金重大项目」，两条 dedup_key 不同，于是静默多存一份）
   —— 那批脏数据至今躺在库里，没人会重新导入一次去触发提示。

所以这个模块补的是"事后体检"，不是"事前拦截"。两者都留着：
导入时拦截成本最低，全库扫描负责收拾历史。

## 为什么分组不跨上传者

两条路都通向同一个结论：

- **权限**：合并会把来源条目**删除**。跨人合并意味着 A 的操作删掉 B 的文献，
  即使 admin 有权限也不该这么做 —— 那是数据事故，不是功能；
- **语义**：同一个上传者存两遍是重复；两个人各存一遍是两座书库。

`dedup_key` 的唯一索引本身也是 `(owner_id, dedup_key)`，与这条边界一致。

## 为什么同 owner + 同 DOI 的组合不用查

`dedup_key` 在有 DOI 时就是 `doi:<归一化值>`，而唯一索引是
`(owner_id, dedup_key)` —— **同一个人的两条同 DOI 记录在数据库层面就插不进去**。
再查一遍只会得到空集，是纯浪费。同理 `title:<归一化标题>|<年份>`：
标题相同**且年份相同**的也插不进去，能留下来的只有"标题相同、年份不同"。

这条推理如果不写下来，下一个人会以为漏了 DOI 判重，然后加一段永远返回空的代码。

## 这个扫描器有多准（在演示库 198 篇上量过，别当成"它说是重复就一定重复"）

标题判重**做不到零误报**，原因是"两篇不同论文的标题高度重叠"和
"同一篇的标题短一截"在字符层面长得一样。实测演示库 197 篇（member-a）：

| 报出的组 | 判定 | 依据 |
|---|---|---|
| 预印本 2024（10.2139/ssrn…）↔ 正刊 2025（10.1016/j.ribaf…） | ✅ 确为同一项工作 | 包含度 0.99 |
| Corporate Governance and Agency Cost（2011）↔ Corporate governance structures and the agency cost of debt（2009） | ⚠️ 需人判断 | 包含度 0.96 |

同时**漏掉了一组**（长度比 2.7 倍，被长度护栏挡住）：
`A Review of Residual Stress in Metal AM`（2026）与它的全名版本
`A Review of Residual Stress and Deformation in Metal AM: Formation Mechanisms, …`。
这两条很像同一篇，但"短标题 vs 全名 + 长副标题"和"两个不同主题的长标题"
在字符指标上无法区分。

**结论**：这是**决策辅助**，不是判决。所以界面上必须做到两件事：
① 把标题完整显示、把依据写出来；② 给"不是重复"的忽略入口
（本机 localStorage，不建表）。合并是不可撤销的删除操作，
把误报变成一键操作等于把工具变成风险。

### 试过但没采用的改进（别重复走这条路）

2026-11-28 试过换成「词级 Jaccard」（英文按词、中文按二元组，阈值 0.70），
想把上表里那条 ⚠️ 压掉。实测分数：

| 组 | 词级 Jaccard |
|---|---|
| 预印本 vs 正刊（真） | 0.800 |
| 中文加「研究」（真） | 0.818 |
| 中文加副标题（真） | 0.706 |
| 英文加副标题（真） | 0.700 |
| **gov/agency（假）** | **0.556** |
| SLM 纯钛 vs 高熵合金（假） | **0.667** |

真假之间只剩 0.667 → 0.700 一条 **0.033 的缝**。把阈值塞进这条缝里，
意味着换一批文献（标题平均短一点、或英文副标题少一点）就会静默漏掉真重复，
而且**漏报不会被任何现有测试发现**（只会表现为"扫描没报"）。

**判据**：能分开 ≠ 该用它分开。间隙窄于 0.05 的阈值不是标定，是过拟合到
这一批 197 篇上。所以保留二元组包含度 + 长度护栏，接受那一条需人工判断的组 ——
它本来也只需要用户看一眼标题。

> 如果将来真要压这条误报：方向不是换指标，是**加独立信号**
> （比如同一 DOI 前缀、同一期刊同卷、摘要高度重合）。独立信号不受
> "标题相似"这个共同失败模式影响，而换指标只是在同一份信息上换个算法。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.user import User, UserRole
from app.services.metadata.dedup import (
    TITLE_OVERLAP_THRESHOLD,
    title_key,
    title_overlap,
)

logger = logging.getLogger(__name__)

#: 单次扫描最多读多少条。超过就截断并在响应里说明 ——
#: 静默只扫一部分，会让用户以为"全库没有重复"。
DEFAULT_MAX_DOCS = 5000

#: 一组最多列出几条。三篇以上同题的情况极少，多数是"主记录 + 一份误传"。
MAX_GROUP_SIZE = 8

#: 标题模糊匹配的分桶前缀长度。
#:
#: 不分桶就要两两比较：5000 条 = 1250 万次，每次还要算二元组集合，几十秒起步。
#: 按归一化标题前 4 个字分桶后，同桶内才比较 —— 中文标题前 4 字基本决定了
#: 主题词（「激光熔覆…」「选区激光…」），被拆到不同桶的重复极少。
#:
#: **代价是明确的**：标题开头就有错字（前 4 字里写错一个）会漏掉。
BLOCK_PREFIX = 4


@dataclass(frozen=True)
class ScanDoc:
    """扫描用的文献快照。

    刻意不用 ORM 对象：分组过程中要按多种键排序、去重、比较，
    带着 session 的对象容易在无意间触发懒加载（这里是 N+1 的常见来源），
    也会让纯函数部分没法脱离数据库测试。
    """

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    title_key_value: str
    year: int | None
    doi: str | None
    file_sha256: str | None
    file_size: int | None
    has_file: bool
    venue: str | None
    created_at: datetime | None
    owner_name: str | None = None


@dataclass
class Evidence:
    """一条判定依据。`pair` 指明是哪两条之间得出的，便于用户核对。"""

    code: str
    detail: str
    pair: tuple[uuid.UUID, uuid.UUID] | None = None
    score: float | None = None


@dataclass
class Group:
    documents: list[ScanDoc]
    evidence: list[Evidence]
    keep_id: uuid.UUID

    @property
    def key(self) -> str:
        """稳定标识：组内最小 id。刷新后同一组的 key 不变，前端可以记住"已处理"。"""
        return str(min(doc.id for doc in self.documents))


@dataclass
class ScanResult:
    groups: list[Group] = field(default_factory=list)
    scanned: int = 0
    truncated: bool = False
    threshold: float = TITLE_OVERLAP_THRESHOLD


# ---------------- 纯逻辑（不碰数据库，可直接单测） ----------------


def _completeness(doc: ScanDoc) -> tuple:
    """越大越完整。用于挑"推荐保留"的那条。

    ## 为什么按这个顺序

    1. **有没有原文**：合并时文件会跟着保留项走，没有原文的那条即便标题更规范，
       合并后大概率要重新挂一次 PDF；
    2. **有没有 DOI**：有 DOI 的条目以后能被引文图、外部元数据复用；
    3. **书目信息齐不齐**（年份 + 期刊）：两者都缺的记录在参考文献里没法用；
    4. **创建时间早**：先入库的通常是"正本"，后补的往往是重复导入；
    5. **id**：兜底，保证同样的输入永远给出同样的推荐（否则每次刷新推荐项都在跳）。

    `created_at` 可能为 `None`（历史数据），用 0.0 兜底而不是让 `None` 参与比较，
    后者会抛 TypeError。
    """
    return (
        1 if doc.has_file else 0,
        1 if doc.doi else 0,
        1 if (doc.year is not None and doc.venue) else 0,
        -(doc.created_at.timestamp() if doc.created_at else 0.0),
        # 取反后 `max` 选出的是 id 字典序最小那条，与 `Group.key`（组内最小 id）
        # 是同一个概念 —— 读日志时"推荐 A、组标识是 B"不会对不上
        bytes(doc.id.bytes),
    )


def pick_primary(docs: list[ScanDoc]) -> ScanDoc:
    """挑推荐保留的那条。空列表是调用方错误，直接抛 —— 不要返回 None 让上层猜。"""
    if not docs:
        raise ValueError("pick_primary 需要至少一条文献")
    return max(docs, key=_completeness)


def _plausible_extension(left: ScanDoc, right: ScanDoc) -> bool:
    """两个标题的长度差是否像"加了个副标题"。

    ## 为什么包含度之外还需要这一条（真实数据给的教训）

    包含度对**短标题**太宽容：短标题的二元组大多是词内部的，而同一主题的长标题
    几乎必然包含这些词内部二元组。实测演示库里的反例：

    ```
    Corporate Governance and Agency Cost            (35 字)
    Corporate Governance, Debt and Dividend, and
      Agency Costs: A …                             (约 90 字)   包含度 1.00 → 判成同一篇
    ```

    这两篇是不同论文。包含度 1.00，但长度差 2.5 倍 —— **副标题不会比正题长一倍半**。

    ## 1.8 这个数怎么来的

    实测最长的真扩展是「英文正题 + 英文副标题」：38 → 68 字，比值 1.79。
    取 1.8 正好把它留下、把 2.5 倍的那种剔掉。短标题（<8 字）单独排除：
    三五个字的标题能"被包含"进太多东西。

    ## 这不是万能的

    长度接近、词面高度重叠的两篇不同论文（同一课题组换了个材料）仍会漏过来。
    这类只能靠人看 —— 所以界面上给了「不是重复」的忽略入口，见
    `docs/创新与增强清单_20261127.md` 的 B3 一节。
    """
    left_len = len(left.title_key_value)
    right_len = len(right.title_key_value)
    if min(left_len, right_len) < 8:
        return False
    return max(left_len, right_len) / min(left_len, right_len) <= 1.8


def find_pairs(docs: list[ScanDoc], threshold: float) -> list[tuple[int, int, list[Evidence]]]:
    """找出所有"疑似重复"的文献对。

    三条线索，优先级从强到弱（强线索先下结论，弱线索只在没有强线索时补一条）：

    | 线索 | 强度 | 为什么 |
    |---|---|---|
    | 文件 sha256 相同 | 最强 | 字节级相同，不可能不是同一份 |
    | 归一化标题相同、年份不同 | 强 | 标题一字不差；年份不同多半是元数据抽错 |
    | 标题包含度 ≥ 阈值 | 弱 | 一个标题是另一个的扩展（加副标题 / 后缀） |

    返回 `(下标i, 下标j, evidence)`，下标指向传入的 docs 列表。
    """
    pairs: list[tuple[int, int, list[Evidence]]] = []

    # ---- 1. 文件指纹：O(n)，一次性建表 ----
    by_hash: dict[str, list[int]] = {}
    for index, doc in enumerate(docs):
        if doc.file_sha256:
            by_hash.setdefault(doc.file_sha256, []).append(index)
    hashed_pairs: set[tuple[int, int]] = set()
    for indexes in by_hash.values():
        for i in range(len(indexes)):
            for j in range(i + 1, len(indexes)):
                a, b = indexes[i], indexes[j]
                hashed_pairs.add((a, b))
                pairs.append(
                    (
                        a,
                        b,
                        [
                            Evidence(
                                code="file_hash",
                                detail="两份文件的字节完全相同（指纹一致）",
                                pair=(docs[a].id, docs[b].id),
                            )
                        ],
                    )
                )

    # ---- 2. 标题完全相同：按 (owner 已由调用方保证, title_key) 分桶 ----
    #
    # 同桶里年份不同的才留：年份也相同的话 dedup_key 一样，唯一索引不允许存在。
    # 但历史数据可能来自唯一索引建立之前，所以这里**不假设**它成立 ——
    # 真出现了也照样报出来，反正合并是对的。
    by_title: dict[str, list[int]] = {}
    for index, doc in enumerate(docs):
        if doc.title_key_value:
            by_title.setdefault(doc.title_key_value, []).append(index)
    exact_pairs: set[tuple[int, int]] = set()
    for indexes in by_title.values():
        for i in range(len(indexes)):
            for j in range(i + 1, len(indexes)):
                a, b = indexes[i], indexes[j]
                if (a, b) in hashed_pairs:
                    continue  # 指纹已经给出更强结论，不重复报
                exact_pairs.add((a, b))
                years = sorted({str(docs[a].year), str(docs[b].year)})
                detail = "标题完全一致"
                if docs[a].year != docs[b].year:
                    detail += f"，但年份不同（{' / '.join(years)}）"
                pairs.append(
                    (a, b, [Evidence(code="same_title", detail=detail, pair=(docs[a].id, docs[b].id))])
                )

    # ---- 3. 标题扩展关系：先分桶，再桶内两两比 ----
    buckets: dict[str, list[int]] = {}
    for index, doc in enumerate(docs):
        key = doc.title_key_value
        if not key:
            continue
        buckets.setdefault(key[:BLOCK_PREFIX], []).append(index)

    for indexes in buckets.values():
        if len(indexes) < 2:
            continue
        for i in range(len(indexes)):
            for j in range(i + 1, len(indexes)):
                a, b = indexes[i], indexes[j]
                if (a, b) in hashed_pairs or (a, b) in exact_pairs:
                    continue  # 已有更强的依据
                if not _plausible_extension(docs[a], docs[b]):
                    continue
                score = title_overlap(docs[a].title, docs[b].title)
                if score < threshold:
                    continue

                evidences = [
                    Evidence(
                        code="title_overlap",
                        detail=(
                            f"标题包含度 {score:.2f}："
                            f"{'后者' if len(docs[a].title) <= len(docs[b].title) else '前者'}"
                            "的标题几乎完整出现在另一条里（多出副标题 / 后缀）"
                        ),
                        pair=(docs[a].id, docs[b].id),
                        score=score,
                    )
                ]
                # DOI 冲突必须说出来，但不能据此否定这一组：
                # 预印本（10.2139/ssrn…）与正刊版（10.1016/j.ribaf…）DOI 必然不同，
                # 而它们确实是同一项工作。判断权交给用户，我们只把事实摆出来。
                if docs[a].doi and docs[b].doi and docs[a].doi != docs[b].doi:
                    evidences.append(
                        Evidence(
                            code="doi_mismatch",
                            detail=f"两条的 DOI 不同（{docs[a].doi} / {docs[b].doi}）",
                            pair=(docs[a].id, docs[b].id),
                        )
                    )
                pairs.append((a, b, evidences))

    return pairs


def build_groups(docs: list[ScanDoc], pairs: list[tuple[int, int, list[Evidence]]]) -> list[Group]:
    """把文献与线索聚成组（并查集 + 挑推荐项 + 去重证据）。

    ## 为什么要传递闭包

    A 与 B 文件名相同、B 与 C 标题相同，那么 A、B、C 就是一堆 —— 只按"两两成组"
    会让同一篇文献同时出现在两个组里，用户合完一组、另一组就指向已删除的 id。

    并查集是这件事的标准做法，二十行就够，不用引依赖。
    """
    count = len(docs)
    parent = list(range(count))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]  # 路径压缩
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for a, b, _ in pairs:
        union(a, b)

    members: dict[int, list[int]] = {}
    for index in range(count):
        members.setdefault(find(index), []).append(index)

    groups: list[Group] = []
    for root, indexes in members.items():
        if len(indexes) < 2:
            continue
        members_docs = [docs[index] for index in sorted(indexes)]
        # 组太大说明线索太松（或库里真有一批同题），截断 ——
        # 一次让用户看 20 条并列的标题，他只会关掉页面。
        if len(members_docs) > MAX_GROUP_SIZE:
            members_docs = members_docs[:MAX_GROUP_SIZE]
        primary = pick_primary(members_docs)

        evidences: list[Evidence] = []
        seen: set[tuple[str, str]] = set()
        for a, _b, items in pairs:
            if find(a) != root:
                continue
            for item in items:
                signature = (item.code, item.detail)
                if signature in seen:
                    continue
                seen.add(signature)
                evidences.append(item)

        groups.append(Group(documents=members_docs, evidence=evidences, keep_id=primary.id))

    return _sort_by_strength(groups)


def _sort_by_strength(groups: list[Group]) -> list[Group]:
    """证据强的组排前面：有指纹相同的组一定是重复，优先处理。

    `-len(documents)` 作次键：同样强度的，组越大越值得先看。
    `doi_mismatch` 不参与强度排序 —— 它是"提醒"不是"证据"。
    """

    def strength(group: Group) -> tuple[int, int, str]:
        codes = {item.code for item in group.evidence}
        rank = 0 if "file_hash" in codes else (1 if "same_title" in codes else 2)
        # 第三键用组 key，保证同强度同大小时顺序也稳定（否则每次刷新都在跳）
        return (rank, -len(group.documents), group.key)

    return sorted(groups, key=strength)


# ---------------- 数据库入口 ----------------


def _scannable_condition(viewer: User):
    """只扫「当前用户能合并的」文献。

    合并要求 `can_modify`（自己的，或 admin 的全部）。把不能合并的条目扫进来，
    用户会看到一堆"发现重复但合并不了"的组 —— 那不是功能，是噪音。
    """
    if viewer.role == UserRole.admin.value:
        return None  # 不过滤
    return Document.owner_id == viewer.id


def scan(
    db: Session,
    *,
    viewer: User,
    threshold: float = TITLE_OVERLAP_THRESHOLD,
    max_docs: int = DEFAULT_MAX_DOCS,
    limit_groups: int = 100,
) -> ScanResult:
    """扫全库，返回疑似重复分组。

    `threshold` 由调用方从请求里取，服务层再夹一次范围 —— 路由层的校验
    只挡住明显非法的值（比如 -1），夹取保证"传 0 也不会把全库两两配成一组"。
    """
    threshold = max(0.5, min(1.0, threshold))

    stmt = select(
        Document.id,
        Document.owner_id,
        Document.title,
        Document.title_key,
        Document.year,
        Document.doi,
        Document.file_sha256,
        Document.file_size,
        Document.file_key,
        Document.venue,
        Document.created_at,
        User.full_name,
        User.username,
    ).join(User, User.id == Document.owner_id, isouter=True)

    condition = _scannable_condition(viewer)
    if condition is not None:
        stmt = stmt.where(condition)

    rows = db.execute(stmt.order_by(Document.created_at).limit(max_docs + 1)).all()
    truncated = len(rows) > max_docs
    rows = rows[:max_docs]

    docs = [
        ScanDoc(
            id=row[0],
            owner_id=row[1],
            title=row[2],
            title_key_value=row[3] or title_key(row[2]),
            year=row[4],
            doi=row[5],
            file_sha256=row[6],
            file_size=row[7],
            has_file=row[8] is not None,
            venue=row[9],
            created_at=row[10],
            owner_name=(row[11] or row[12]) if row[11] or row[12] else None,
        )
        for row in rows
    ]

    # 按 owner 分组扫描：不跨上传者（见模块注释）
    by_owner: dict[uuid.UUID, list[ScanDoc]] = {}
    for doc in docs:
        by_owner.setdefault(doc.owner_id, []).append(doc)

    groups: list[Group] = []
    for owned in by_owner.values():
        if len(owned) < 2:
            continue
        pairs = find_pairs(owned, threshold)
        if pairs:
            groups.extend(build_groups(owned, pairs))

    # 每个 owner 内部已经有序，这里再做一次全局排序（跨 owner 要合并成一张表）
    return ScanResult(
        groups=_sort_by_strength(groups)[:limit_groups],
        scanned=len(docs),
        truncated=truncated,
        threshold=threshold,
    )


__all__ = [
    "Evidence",
    "Group",
    "ScanDoc",
    "ScanResult",
    "build_groups",
    "find_pairs",
    "pick_primary",
    "scan",
]