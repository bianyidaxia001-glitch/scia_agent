"""文献标注（B3-14）。

## 判据（计划表原文）

「5 种标注都能画；缩放后位置不漂」

## 「位置不漂」在这里怎么被测

后端只能验「存进去什么、取出来什么」——所以这里的断言重点是**坐标契约**：

- 归一化值（0~1）原样往返，不做任何取整或换算；
- 越界值必须被挡（`x+w > 1` 说明前端把像素传上来了，那正是「换屏就错位」的成因）；
- 负数 / 大于 1 一律 422。

真正的「缩放后不漂」在前端单测（`annotation-coords.spec.ts`：同一份归一化矩形
在 50% / 100% / 300% 下换算出的像素位置，反算回来必须一致）与浏览器验收里。
"""

import uuid

from app.models.annotation import DocumentAnnotation
from app.models.audit import AuditLog
from app.models.document import Document, DocumentSource, DocumentVisibility

LIB = "/api/v1/library"


def _doc(db, user, *, visibility=DocumentVisibility.private.value) -> Document:
    doc = Document(
        title="标注测试文献",
        authors=[],
        authors_text="",
        keywords=[],
        keywords_text="",
        owner_id=user.id,
        source_type=DocumentSource.manual.value,
        visibility=visibility,
        dedup_key=f"k-{uuid.uuid4()}",
        title_key=f"t-{uuid.uuid4()}",
        tags=[],
    )
    db.add(doc)
    db.commit()
    return doc


def _body(**overrides) -> dict:
    payload = {
        "page": 3,
        "kind": "highlight",
        "color": "yellow",
        "rects": [
            {"x": 0.12345, "y": 0.22345, "w": 0.32345, "h": 0.01345},
            {"x": 0.12345, "y": 0.25345, "w": 0.22345, "h": 0.01345},
        ],
        "text": "被划线的原文",
        "comment": None,
    }
    payload.update(overrides)
    return payload


class TestCreate:
    def test_roundtrip_keeps_normalized_values(self, client, db, make_user, bearer):
        """归一化坐标原样往返 —— 任何取整都会在 300% 下偏出几个像素。"""
        user = make_user(email="b314-a@imut.edu.cn")
        doc = _doc(db, user)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=_body()
        )

        assert resp.status_code == 201, resp.text
        created = resp.json()
        assert created["page"] == 3
        assert created["kind"] == "highlight"
        assert created["color"] == "yellow"
        assert created["rects"][0] == {
            "x": 0.12345,
            "y": 0.22345,
            "w": 0.32345,
            "h": 0.01345,
        }
        assert len(created["rects"]) == 2
        assert created["text"] == "被划线的原文"

    def test_all_five_kinds(self, client, db, make_user, bearer):
        """5 种形态都要能建（判据「5 种标注都能画」的后端半边）。"""
        user = make_user(email="b314-b@imut.edu.cn")
        doc = _doc(db, user)
        kinds = ["highlight", "underline", "strikeout", "area", "note"]

        for kind in kinds:
            payload = _body(kind=kind)
            if kind == "note":
                payload["comment"] = "这里要回看"
            resp = client.post(
                f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=payload
            )
            assert resp.status_code == 201, f"{kind}: {resp.text}"

        rows = client.get(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user)
        ).json()
        assert [item["kind"] for item in rows["items"]] == kinds

    def test_note_requires_comment(self, client, db, make_user, bearer):
        """便签没有备注 = 页面上一个点不开的灰块。"""
        user = make_user(email="b314-c@imut.edu.cn")
        doc = _doc(db, user)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(user),
            json=_body(kind="note", comment=None),
        )

        assert resp.status_code == 422
        assert "便签" in resp.text

    def test_area_can_have_no_text(self, client, db, make_user, bearer):
        """区域框选框的是图，没有文字是正常的。"""
        user = make_user(email="b314-d@imut.edu.cn")
        doc = _doc(db, user)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(user),
            json=_body(kind="area", text=None, color="blue"),
        )

        assert resp.status_code == 201
        assert resp.json()["text"] is None

    def test_blank_text_becomes_none(self, client, db, make_user, bearer):
        user = make_user(email="b314-e@imut.edu.cn")
        doc = _doc(db, user)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(user),
            json=_body(text="   "),
        )

        assert resp.json()["text"] is None

    def test_created_on_someone_elses_shared_document(self, client, db, make_user, bearer):
        """别人的团队可见文献上也能做**自己的**批注 —— 读别人的论文划线是正常用法。"""
        owner = make_user(email="b314-owner@imut.edu.cn")
        reader = make_user(email="b314-reader@imut.edu.cn")
        doc = _doc(db, owner, visibility=DocumentVisibility.team.value)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(reader), json=_body()
        )

        assert resp.status_code == 201, resp.text
        # 但标注属 reader 自己
        mine = client.get(f"{LIB}/documents/{doc.id}/annotations", headers=bearer(reader)).json()
        assert mine["total"] == 1
        theirs = client.get(f"{LIB}/documents/{doc.id}/annotations", headers=bearer(owner)).json()
        assert theirs["total"] == 0

    def test_invisible_document_is_404(self, client, db, make_user, bearer):
        owner = make_user(email="b314-owner2@imut.edu.cn")
        other = make_user(email="b314-other2@imut.edu.cn")
        doc = _doc(db, owner, visibility=DocumentVisibility.private.value)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(other), json=_body()
        )

        assert resp.status_code == 404


class TestCoordinateGuards:
    """「存像素换屏就错位」的可执行防线。"""

    def test_pixel_like_values_rejected(self, client, db, make_user, bearer):
        """传 612 这种像素值必须 422 —— 一旦落库，每个缩放下都画到页外。"""
        user = make_user(email="b314-f@imut.edu.cn")
        doc = _doc(db, user)

        for bad in (
            {"x": 612, "y": 100, "w": 200, "h": 12},
            {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1, "extra": 1},
        ):
            resp = client.post(
                f"{LIB}/documents/{doc.id}/annotations",
                headers=bearer(user),
                json=_body(rects=[bad]),
            )
            assert resp.status_code == 422, f"{bad} 竟然通过了：{resp.text}"

    def test_rect_over_page_edge_rejected(self, client, db, make_user, bearer):
        """`x + w > 1`：说明前端算坐标时把页边距加进去了，落库后一定偏。"""
        user = make_user(email="b314-g@imut.edu.cn")
        doc = _doc(db, user)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(user),
            json=_body(rects=[{"x": 0.8, "y": 0.1, "w": 0.3, "h": 0.05}]),
        )

        assert resp.status_code == 422
        assert "超出页面" in resp.text

    def test_negative_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b314-h@imut.edu.cn")
        doc = _doc(db, user)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(user),
            json=_body(rects=[{"x": -0.1, "y": 0.1, "w": 0.2, "h": 0.02}]),
        )

        assert resp.status_code == 422

    def test_empty_rects_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b314-i@imut.edu.cn")
        doc = _doc(db, user)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=_body(rects=[])
        )

        assert resp.status_code == 422

    def test_page_zero_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b314-j@imut.edu.cn")
        doc = _doc(db, user)

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=_body(page=0)
        )

        assert resp.status_code == 422


class TestList:
    def test_filter_by_page(self, client, db, make_user, bearer):
        user = make_user(email="b314-k@imut.edu.cn")
        doc = _doc(db, user)
        for page in (1, 3, 3):
            client.post(
                f"{LIB}/documents/{doc.id}/annotations",
                headers=bearer(user),
                json=_body(page=page),
            )

        all_rows = client.get(f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user)).json()
        page3 = client.get(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), params={"page": 3}
        ).json()

        assert all_rows["total"] == 3
        assert page3["total"] == 2
        assert all(item["page"] == 3 for item in page3["items"])

    def test_sorted_by_page(self, client, db, make_user, bearer):
        user = make_user(email="b314-l@imut.edu.cn")
        doc = _doc(db, user)
        for page in (5, 2, 9):
            client.post(
                f"{LIB}/documents/{doc.id}/annotations",
                headers=bearer(user),
                json=_body(page=page),
            )

        rows = client.get(f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user)).json()

        assert [item["page"] for item in rows["items"]] == [2, 5, 9]

    def test_other_users_annotations_not_listed(self, client, db, make_user, bearer):
        owner = make_user(email="b314-m1@imut.edu.cn")
        other = make_user(email="b314-m2@imut.edu.cn")
        doc = _doc(db, owner, visibility=DocumentVisibility.public.value)
        client.post(f"{LIB}/documents/{doc.id}/annotations", headers=bearer(owner), json=_body())

        assert (
            client.get(f"{LIB}/documents/{doc.id}/annotations", headers=bearer(other)).json()["total"]
            == 0
        )


class TestUpdateDelete:
    def test_change_color_and_comment(self, client, db, make_user, bearer):
        user = make_user(email="b314-n@imut.edu.cn")
        doc = _doc(db, user)
        created = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=_body()
        ).json()

        resp = client.patch(
            f"{LIB}/annotations/{created['id']}",
            headers=bearer(user),
            json={"color": "green", "comment": "回头核对这个数"},
        )

        assert resp.status_code == 200
        assert resp.json()["color"] == "green"
        assert resp.json()["comment"] == "回头核对这个数"

    def test_comment_can_be_cleared(self, client, db, make_user, bearer):
        """`comment: null` 是「清空」，不是「不改」—— 靠 `exclude_unset` 分开。"""
        user = make_user(email="b314-o@imut.edu.cn")
        doc = _doc(db, user)
        created = client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(user),
            json=_body(comment="先写点东西"),
        ).json()

        resp = client.patch(
            f"{LIB}/annotations/{created['id']}", headers=bearer(user), json={"comment": None}
        )

        assert resp.status_code == 200
        assert resp.json()["comment"] is None

    def test_cannot_move_rects(self, client, db, make_user, bearer):
        """位置不可改：拖一下矩形就静默改锚点，侧栏页码与图上位置会对不上。"""
        user = make_user(email="b314-p@imut.edu.cn")
        doc = _doc(db, user)
        created = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=_body()
        ).json()

        resp = client.patch(
            f"{LIB}/annotations/{created['id']}",
            headers=bearer(user),
            json={"rects": [{"x": 0.5, "y": 0.5, "w": 0.1, "h": 0.1}]},
        )

        assert resp.status_code == 422  # extra="forbid"

    def test_delete(self, client, db, make_user, bearer):
        user = make_user(email="b314-q@imut.edu.cn")
        doc = _doc(db, user)
        created = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=_body()
        ).json()

        assert client.delete(f"{LIB}/annotations/{created['id']}", headers=bearer(user)).status_code == 204
        assert (
            client.get(f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user)).json()["total"]
            == 0
        )

    def test_cannot_touch_others_annotation(self, client, db, make_user, bearer):
        """别人的标注一律 404（403 等于确认它存在，而 uuid 是可枚举的）。"""
        owner = make_user(email="b314-r1@imut.edu.cn")
        other = make_user(email="b314-r2@imut.edu.cn")
        doc = _doc(db, owner, visibility=DocumentVisibility.public.value)
        created = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(owner), json=_body()
        ).json()

        assert (
            client.patch(
                f"{LIB}/annotations/{created['id']}", headers=bearer(other), json={"color": "blue"}
            ).status_code
            == 404
        )
        assert client.delete(f"{LIB}/annotations/{created['id']}", headers=bearer(other)).status_code == 404

    def test_audit_written(self, client, db, make_user, bearer):
        user = make_user(email="b314-s@imut.edu.cn")
        doc = _doc(db, user)
        created = client.post(
            f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=_body()
        ).json()
        client.patch(f"{LIB}/annotations/{created['id']}", headers=bearer(user), json={"color": "pink"})
        client.delete(f"{LIB}/annotations/{created['id']}", headers=bearer(user))

        db.expire_all()
        actions = [
            row.action
            for row in db.query(AuditLog)
            .filter(AuditLog.action.like("document.annotation.%"))
            .all()
        ]
        assert sorted(actions) == [
            "document.annotation.create",
            "document.annotation.delete",
            "document.annotation.update",
        ]


class TestCascade:
    def test_deleting_document_removes_annotations(self, client, db, make_user, bearer):
        """删文献时标注不能留成孤儿行（迁移里写了 CASCADE）。"""
        user = make_user(email="b314-t@imut.edu.cn")
        doc = _doc(db, user)
        client.post(f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=_body())

        doc_id = doc.id
        assert client.delete(f"{LIB}/documents/{doc_id}", headers=bearer(user)).status_code == 204

        db.expire_all()
        assert (
            db.query(DocumentAnnotation).filter(DocumentAnnotation.document_id == doc_id).count() == 0
        )
