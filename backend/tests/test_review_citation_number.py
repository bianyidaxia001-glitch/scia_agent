"""综述详情的引用序号（B4-6b）。

## 为什么序号由后端算

正文角标从 `[K6]` 变成 `[3]` 之后，**屏幕上和导出的 Word 必须是同一套编号** ——
否则学生照着屏幕核对导师手里的稿子，`[3]` 与 `[3]` 指向两篇不同文献，而且
没有任何报错。所以序号只有一个来源：`review_export.citation_numbering`。

## 三条要守的规则

1. 序号按**正文首次出现顺序**，不是 `K` 序号（`K6` 可能排第 1）；
2. 小写键 `k2` 与 `K2` 是同一条，不归一化会查不到映射、`number` 变 `null`；
3. 登记表里没有的键（正文引用了但没登记）本来就不该出现在 `citations` 里，
   这里只保证「在列表里的每条都有号」。
"""

from __future__ import annotations

import uuid

from app.models.review import Review

REVIEWS = "/api/v1/reviews"


def _citation(key: str, title: str) -> dict:
    return {
        "key": key,
        "chunk_id": str(uuid.uuid4()),
        "document_id": str(uuid.uuid4()),
        "document_title": title,
        "authors": [],
        "year": 2024,
        "venue": "AM",
        "chunk_index": 0,
        "char_start": 0,
        "char_end": 10,
        "snippet": f"{title} 的片段",
    }


def _make_review(db, user, content: dict, *, title: str = "序号测试") -> Review:
    review = Review(
        title=title,
        topic="激光熔覆",
        status="completed",
        owner_id=user.id,
        doc_ids=[],
        document_count=4,
        chunk_count=4,
        content=content,
    )
    db.add(review)
    db.commit()
    db.refresh(review)
    return review


def _content() -> dict:
    """登记顺序 K1..K4，正文首次出现却是 K3 → K1 → K4；K2 没被引用。

    真实数据就是这样：`citations` 按检索命中顺序登记，正文按写作需要引用。
    """
    return {
        "sections": [
            {
                "key": "background",
                "heading": "研究背景",
                "content": "第一篇说致密度随速度下降 [K3]。第二篇补充孔隙机制 [K1]。",
                "citations": ["K1", "K3"],
                "revision": 1,
            },
            {
                "key": "gaps",
                "heading": "研究空白",
                "content": "跨材料验证仍然缺失 [K4]。",
                "citations": ["K4"],
                "revision": 1,
            },
        ],
        "research_gaps": ["跨材料验证缺失 [K4]"],
        "citations": [
            _citation("K1", "文献一"),
            _citation("K2", "文献二"),
            _citation("K3", "文献三"),
            _citation("K4", "文献四"),
        ],
    }


class TestCitationNumber:
    def test_number_follows_first_appearance(self, client, db, make_user, bearer):
        user = make_user(email="b46b-a@imut.edu.cn")
        review = _make_review(db, user, _content())

        body = client.get(f"{REVIEWS}/{review.id}", headers=bearer(user)).json()
        numbers = {item["key"]: item["number"] for item in body["citations"]}

        assert numbers["K3"] == 1, "正文先出现的就是第 1 条，与 K 序号无关"
        assert numbers["K1"] == 2
        assert numbers["K4"] == 3
        assert numbers["K2"] == 4, "登记了但正文没引用：排最后，但仍要有号"

    def test_number_matches_export(self, client, db, make_user, bearer):
        """接口给的序号必须与导出的 Word 一致 —— 这是本项存在的理由。"""
        from io import BytesIO

        from docx import Document

        from app.services import review_export

        user = make_user(email="b46b-b@imut.edu.cn")
        review = _make_review(db, user, _content())

        body = client.get(f"{REVIEWS}/{review.id}", headers=bearer(user)).json()
        citations = body["citations"]
        # 接口侧：按 number 排序后的文献标题序列
        api_order = [
            item["document_title"]
            for item in sorted(citations, key=lambda item: item["number"])
        ]

        document = Document(BytesIO(review_export.to_docx(review)))
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
        start = paragraphs.index("引用来源")
        lines = [line for line in paragraphs[start + 1 :] if line.strip()]

        # 导出侧：列表按新号升序，每行 `[n]，标题，…`
        assert [line.split("，")[0] for line in lines] == [
            f"[{index}]" for index in range(1, len(citations) + 1)
        ]
        assert [line.split("，")[1] for line in lines] == api_order

    def test_lowercase_key_gets_number(self, client, db, make_user, bearer):
        """库里存 `k2` 也要拿到号 —— 不归一化就查不到映射，界面回落成裸 `K2`。"""
        user = make_user(email="b46b-c@imut.edu.cn")
        content = _content()
        content["citations"][2]["key"] = "k3"  # 正文仍写 [K3]
        review = _make_review(db, user, content)

        body = client.get(f"{REVIEWS}/{review.id}", headers=bearer(user)).json()
        numbers = {item["key"]: item["number"] for item in body["citations"]}
        assert numbers["k3"] == 1, "映射表里是大写 K3，小写键必须归一化后才查得到"

    def test_without_citations_all_none(self, client, db, make_user, bearer):
        """没有登记表的老综述：不给号，前端回落到原键。"""
        user = make_user(email="b46b-d@imut.edu.cn")
        review = _make_review(db, user, {"sections": [{"heading": "旧", "content": "旧数据 [K1]"}]})

        body = client.get(f"{REVIEWS}/{review.id}", headers=bearer(user)).json()
        assert body["citations"] == []
