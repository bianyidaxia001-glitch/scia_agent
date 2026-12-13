"""`search_chunks(max_per_document=...)` 的用例（M4，2026-12-13）。

## 这个参数为什么需要测试

它是「给谁看」的分界线：

- **人看检索页** → 每篇最多 2 段，否则同一篇文献的多个段落会把前几名占满，
  用户以为库里只有 1 篇相关文献（实测中文提问时发生过）
- **模型看上下文**（QA / 综述）→ 不去重，它需要同一篇的多个段落才读得懂前因后果

两种语义靠一个默认值 `None` 分开。默认值不能翻转（翻转等于改掉 8 个调用方的行为），
所以必须有用例钉住「传了会去重、不传保持原样」这两件事。

## 造数据的方式

`ensure_chunks` 会把摘要按 `CHUNK_SIZE` 切开。这里把 `CHUNK_SIZE` 调小（140），
让一篇短摘要切出 3–5 段 —— 这样「同一篇占多个位置」才测得出来。
`small_chunks` 夹具与 `test_document_selection.py` 里的同名夹具一致
（那边是模块内定义，不是全局夹具）。
"""

from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.services import rag

#: 同一篇文献里重复出现的关键词。查询它必然命中这篇的多个段落。
KEYWORD = "熔池"

#: 造这篇时**故意让同一篇切出 5 段以上**，且每段都含关键词 ——
#: 只有这样才能造出「前 10 段全来自同一篇」的局面，
#: 才测得出「先截断再去重」那个实现错误（第一版数据只有 2 篇、总段数 <10，
#: 注入 bug 后测试仍然全绿 —— 那是测试数据太弱，不是实现对）。
TEXT_A = (
    "熔池温度梯度导致残余应力累积，进而诱发亚表面孔隙缺陷。"
    "采用同轴高速摄像与红外热像仪同步采集熔池辐射信号，实现缺陷的逐层原位监测。"
    "实验表明扫描速度超过每秒八百毫米时球化缺陷显著增加，熔池形态由连续变为断续。"
    "熔池长度随激光功率线性增大，而熔池宽度受光斑直径主导，二者比值决定熔池的深宽比。"
    "当熔池深宽比超过一点五时，匙孔效应开始出现，熔池底部产生气泡并被快速凝固前沿捕获。"
    "熔池振荡频率与扫描速度呈负相关，振荡幅度与能量密度呈正相关，振荡失稳直接导致球化。"
    "熔池表面张力梯度驱动马兰戈尼对流，对熔池形貌起决定作用，对流方向随温度系数符号改变。"
    "粉末未完全熔化时熔池黏度升高，铺展不充分，形成未熔合缺陷并降低层间结合强度。"
    "保护气流速度过高会吹散熔池上方的金属蒸气羽流，导致熔池塌陷与飞溅增多。"
    "熔池冷却速率介于每秒一万至十万开尔文之间，冷速越高晶粒越细但残余应力越大。"
    "多道搭接时后一道的熔池会重熔前一道的热影响区，形成回火软化带并降低硬度。"
    "熔池辐射强度的波动可作为孔隙形成的先兆信号，提前数十层即可预警。"
)

TEXT_B = (
    "熔池动力学决定成形件的致密度。"
    "高速摄影显示熔池存在周期性的颈缩与断裂，这是球化缺陷的直接成因。"
    "降低扫描速度可稳定熔池，但会增大热影响区，需要在两者之间取平衡。"
)


@pytest.fixture
def small_chunks(monkeypatch):
    """缩小分块尺寸，让短摘要也能切出多段（否则每篇只有 1 段，去重测不出来）。"""
    settings = get_settings()
    # 60 而不是 140：TEXT_A 只有 200 多字，140 只能切出 2 段，
    # 造不出「同篇占满 limit」的局面（第一版就是这个原因，注入 bug 后测试仍全绿）。
    monkeypatch.setattr(settings, "CHUNK_SIZE", 60)
    monkeypatch.setattr(settings, "CHUNK_OVERLAP", 10)
    return settings


def _prepare(db, make_document, owner) -> tuple:
    """造两篇文献并切块。返回 (doc_a, doc_b)。"""
    a = make_document(owner=owner, title="激光选区熔化熔池监测研究", abstract=TEXT_A, paragraphs=1)
    b = make_document(owner=owner, title="熔池动力学与致密度关系", abstract=TEXT_B, paragraphs=1)
    # `ensure_chunks` 在 `rag` 里（不在 library），收的是**文献列表**不是单篇
    rag.ensure_chunks(db, [a, b])
    db.commit()
    return a, b


def _count_per_doc(hits) -> dict:
    counts: dict = {}
    for hit in hits:
        key = hit.document.id
        counts[key] = counts.get(key, 0) + 1
    return counts


def test_without_limit_returns_multiple_chunks_from_same_document(
    db, make_user, make_document, small_chunks
) -> None:
    """**不传 `max_per_document` 时保持历史行为**：同一篇可以占多个位置。

    这是 QA / 综述依赖的语义 —— 模型需要同一篇的几个段落才读得懂。
    如果哪天有人把默认值改成去重，这条会红。
    """
    user = make_user(email="dedup-a@imut.edu.cn")
    _prepare(db, make_document, user)

    hits = rag.search_chunks(db, user=user, query=KEYWORD, limit=10)

    assert len(hits) >= 3, (
        f"只检索到 {len(hits)} 段 —— 分块没生效，后面的去重用例会失去意义"
    )
    counts = _count_per_doc(hits)
    assert max(counts.values()) >= 2, (
        "同一篇文献没有占到多个位置 —— 这个用例的前提不成立"
        "（要么分块切得太粗，要么检索把同篇的段落过滤掉了）"
    )


def test_max_per_document_caps_each_document(
    db, make_user, make_document, small_chunks
) -> None:
    """传 `max_per_document=1` 时，每篇最多 1 段，且条数不因去重而塌陷。"""
    user = make_user(email="dedup-b@imut.edu.cn")
    a, b = _prepare(db, make_document, user)

    hits = rag.search_chunks(db, user=user, query=KEYWORD, limit=10, max_per_document=1)

    counts = _count_per_doc(hits)
    assert all(n == 1 for n in counts.values()), f"某篇被保留了多段：{counts}"
    assert len(hits) == len(counts), "去重后条数应等于涉及的文献数"
    assert len(hits) >= 2, (
        f"只返回 {len(hits)} 条 —— 去重把别的文献也吞掉了。"
        "去重必须**继续往后取**补满 limit，而不是简单砍掉重复项"
    )


def test_max_per_document_two_keeps_two_per_doc(
    db, make_user, make_document, small_chunks
) -> None:
    """检索页用的值（2）：每篇最多 2 段。"""
    user = make_user(email="dedup-c@imut.edu.cn")
    _prepare(db, make_document, user)

    hits = rag.search_chunks(db, user=user, query=KEYWORD, limit=10, max_per_document=2)

    counts = _count_per_doc(hits)
    assert all(n <= 2 for n in counts.values()), f"有文献超过 2 段：{counts}"


def test_dedup_survives_when_one_doc_fills_the_whole_limit(
    db, make_user, make_document, small_chunks
) -> None:
    """**同篇占满前 limit 段时，去重后仍要返回多篇。**

    这是「先 `hits[:limit]` 再去重」那个错误的**唯一**暴露场景：
    如果一篇文献切出的段落数 ≥ limit，前 limit 段可能全来自它，
    截断后去重只剩 1 条 —— 用户以为库里只有 1 篇相关的。

    第一版用例用的是 `limit=10` 而总段数不到 10，截断等于没截，
    所以注入 bug 后测试照样全绿。**这里把 limit 压到 3**，逼出那个场景。
    """
    user = make_user(email="dedup-e@imut.edu.cn")
    _prepare(db, make_document, user)

    unlimited = rag.search_chunks(db, user=user, query=KEYWORD, limit=50)
    per_doc = _count_per_doc(unlimited)
    top_doc, top_count = max(per_doc.items(), key=lambda kv: kv[1])
    assert top_count >= 3, (
        f"排名第一的文献只有 {top_count} 段，造不出「同篇占满」的局面。"
        "TEXT_A 要再写长，或 CHUNK_SIZE 再调小（这条用例的前提）"
    )

    hits = rag.search_chunks(db, user=user, query=KEYWORD, limit=3, max_per_document=1)
    docs = {h.document.id for h in hits}
    assert len(docs) >= 2, (
        f"limit=3 去重后只返回 {len(docs)} 篇 —— 说明实现是「先截断再去重」。"
        f"前 3 段全来自同一篇（该篇共 {top_count} 段），截断后无内容可补。"
    )


def test_max_per_document_fills_limit_by_going_deeper(
    db, make_user, make_document, small_chunks
) -> None:
    """**去重后要补满 limit，而不是让结果变少。**

    ## 这条防的是什么

    实现里如果写成 `hits[:limit]` 再去重，前 10 段若全来自同一篇，去重后只剩 1 条。
    用户看到「1 条结果」，会以为库里没有别的相关文献 —— 而实际上有很多。

    正确顺序是：**按得分遍历全部分页 → 逐篇计数 → 凑满 limit 才停**。
    这条用例用 `limit` 小于总段数、且同篇段落排在前面的数据来验证它不塌。
    """
    user = make_user(email="dedup-d@imut.edu.cn")
    _prepare(db, make_document, user)

    unlimited = rag.search_chunks(db, user=user, query=KEYWORD, limit=50)
    total_docs = len(_count_per_doc(unlimited))
    assert total_docs >= 2, "前提不成立：至少要两篇文献参与"

    # 想要的条数 = 文献数，去重后应该正好凑满（每篇 1 段）
    want = min(total_docs, len(unlimited))
    hits = rag.search_chunks(
        db, user=user, query=KEYWORD, limit=want, max_per_document=1
    )
    assert len(hits) == want, (
        f"要求 {want} 条，只拿到 {len(hits)} 条 —— 去重后没有继续往后补"
    )
