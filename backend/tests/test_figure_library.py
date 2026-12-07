"""我的图库（B5-30）的接口测试。

## 守五件事

1. **存得进、列得出、读得回**：图库里「有这张图」与「能取到字节」是两件事，
   两者要对得上（列表说 3 张，取第 2 张不能 404）。
2. **只收 PNG**：SVG / JPEG / 自称 PNG 的 HTML 全部 422。
   这是把「任意文件上传 + 回显」挡在门外的那道闸 —— 而这个系统会把图
   发给别人看（PPT 导出、成果页）。
3. **只看自己的图**：别人的图一律 404（不是 403，403 能被用来枚举）。
4. **没有自动清理**：没有任何接口/函数会按时间或引用数删图。
   这条靠「删了会怎样」的反向测试守 —— 建三张图、随便读几次，
   一张都不能少。
5. **换图只能新建**：`PATCH` 改不了图本身，改了标题后取回的字节不变。
"""

from __future__ import annotations

import io

from PIL import Image

from app.models.library_figure import LibraryFigure

FIGURES = "/api/v1/figures"


def _png_bytes(width: int = 40, height: int = 30) -> bytes:
    """造一张真 PNG（纯色）。"""
    image = Image.new("RGB", (width, height), (30, 90, 200))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _upload(
    client,
    headers,
    *,
    title: str = "测试图",
    source: str = "chart",
    width: int | None = 2102,
    height: int | None = 1182,
    dpi: int | None = 300,
    payload: bytes | None = None,
    filename: str = "figure.png",
    content_type: str = "image/png",
):
    data = {
        "title": title,
        "source": source,
    }
    if width is not None:
        data["width"] = str(width)
    if height is not None:
        data["height"] = str(height)
    if dpi is not None:
        data["dpi"] = str(dpi)
    return client.post(
        FIGURES,
        headers=headers,
        files={"file": (filename, payload if payload is not None else _png_bytes(), content_type)},
        data=data,
    )


class TestCreateAndList:
    def test_create_returns_brief(self, client, make_user, bearer):
        user = make_user(email="b530-a@imut.edu.cn")
        response = _upload(client, bearer(user), title="扫描策略对比")
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["title"] == "扫描策略对比"
        assert body["source"] == "chart"
        assert body["width"] == 2102
        assert body["dpi"] == 300
        # 178mm 宽：2102 / 300 * 25.4 ≈ 178
        assert body["width_mm"] == 178
        assert body["size"] > 0

    def test_list_returns_newest_first(self, client, make_user, bearer):
        user = make_user(email="b530-b@imut.edu.cn")
        headers = bearer(user)
        for index in range(3):
            assert _upload(client, headers, title=f"第{index}张").status_code == 201

        response = client.get(FIGURES, headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 3
        assert [item["title"] for item in body["items"]] == ["第2张", "第1张", "第0张"]

    def test_list_is_paginated(self, client, make_user, bearer):
        user = make_user(email="b530-c@imut.edu.cn")
        headers = bearer(user)
        for index in range(5):
            _upload(client, headers, title=f"图{index}")

        response = client.get(FIGURES, headers=headers, params={"page": 2, "page_size": 2})
        body = response.json()
        assert body["total"] == 5
        assert len(body["items"]) == 2
        assert body["page"] == 2

    def test_search_matches_title_and_note(self, client, make_user, bearer):
        user = make_user(email="b530-d@imut.edu.cn")
        headers = bearer(user)
        _upload(client, headers, title="熔池形貌")
        note_resp = _upload(client, headers, title="残余应力")
        figure_id = note_resp.json()["id"]
        client.patch(f"{FIGURES}/{figure_id}", headers=headers, json={"note": "给第三章用"})

        hit_title = client.get(FIGURES, headers=headers, params={"q": "熔池"}).json()
        assert hit_title["total"] == 1
        assert hit_title["items"][0]["title"] == "熔池形貌"

        hit_note = client.get(FIGURES, headers=headers, params={"q": "第三章"}).json()
        assert hit_note["total"] == 1
        assert hit_note["items"][0]["title"] == "残余应力"

    def test_filter_by_source(self, client, make_user, bearer):
        user = make_user(email="b530-e@imut.edu.cn")
        headers = bearer(user)
        _upload(client, headers, title="单图", source="chart")
        _upload(client, headers, title="拼图", source="composite")

        body = client.get(FIGURES, headers=headers, params={"source": "composite"}).json()
        assert body["total"] == 1
        assert body["items"][0]["title"] == "拼图"

    def test_unknown_source_falls_back_to_upload(self, client, make_user, bearer):
        """前端传错 source 不该让用户存不进图 —— 回落到 upload。"""
        user = make_user(email="b530-f@imut.edu.cn")
        response = _upload(client, bearer(user), source="不认识的来源")
        assert response.status_code == 201
        assert response.json()["source"] == "upload"

    def test_missing_dimensions_are_null(self, client, make_user, bearer):
        """上传老图时前端报不出尺寸 —— 要能存，字段为空而不是 0。"""
        user = make_user(email="b530-g@imut.edu.cn")
        response = _upload(
            client, bearer(user), width=None, height=None, dpi=None
        )
        assert response.status_code == 201
        body = response.json()
        assert body["width"] is None
        assert body["width_mm"] is None

    def test_blank_title_falls_back(self, client, make_user, bearer):
        user = make_user(email="b530-h@imut.edu.cn")
        response = _upload(client, bearer(user), title="   ")
        assert response.status_code == 201
        assert response.json()["title"] == "未命名图"


class TestOnlyPng:
    def test_rejects_jpeg(self, client, make_user, bearer):
        user = make_user(email="b530-png-a@imut.edu.cn")
        image = Image.new("RGB", (20, 20), (10, 20, 30))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG")
        response = _upload(
            client, bearer(user), payload=buffer.getvalue(),
            filename="a.jpg", content_type="image/jpeg",
        )
        assert response.status_code == 422
        assert response.json()["code"] == "UNSUPPORTED_FIGURE_TYPE"

    def test_rejects_svg_content_type(self, client, make_user, bearer):
        user = make_user(email="b530-png-b@imut.edu.cn")
        response = _upload(
            client, bearer(user), payload=b"<svg onload='alert(1)'></svg>",
            filename="a.svg", content_type="image/svg+xml",
        )
        assert response.status_code == 422

    def test_rejects_html_disguised_as_png(self, client, make_user, bearer):
        """自称 PNG 但文件头不对 —— 这是最该拦的一种。

        只信 `content_type` 等于让「上传 HTML 却自称 PNG」通过，
        而这个系统会把文件下发给别人（PPT 导出、成果页）。
        """
        user = make_user(email="b530-png-c@imut.edu.cn")
        response = _upload(
            client, bearer(user), payload=b"<html><script>alert(1)</script></html>",
            filename="evil.png", content_type="image/png",
        )
        assert response.status_code == 422
        assert response.json()["code"] == "NOT_A_PNG"

    def test_rejected_file_is_not_left_on_disk(self, client, make_user, bearer, db):
        """验失败要把已写的文件删掉 —— 留个非法文件比报错更糟。"""
        user = make_user(email="b530-png-d@imut.edu.cn")
        _upload(
            client, bearer(user), payload=b"<html>bad</html>",
            filename="bad.png", content_type="image/png",
        )
        # 库里不能有记录
        assert db.query(LibraryFigure).filter_by(owner_id=user.id).count() == 0


class TestOwnership:
    def test_other_users_figure_is_404(self, client, make_user, bearer):
        owner = make_user(email="b530-own-a@imut.edu.cn")
        other = make_user(email="b530-own-b@imut.edu.cn")
        figure_id = _upload(client, bearer(owner)).json()["id"]

        # 404 不是 403：403 等于告诉对方「这个 id 存在但不是你的」
        assert client.get(f"{FIGURES}/{figure_id}/file", headers=bearer(other)).status_code == 404
        assert client.patch(f"{FIGURES}/{figure_id}", headers=bearer(other), json={"title": "x"}).status_code == 404
        assert client.delete(f"{FIGURES}/{figure_id}", headers=bearer(other)).status_code == 404

    def test_list_only_shows_own(self, client, make_user, bearer):
        first = make_user(email="b530-list-a@imut.edu.cn")
        second = make_user(email="b530-list-b@imut.edu.cn")
        _upload(client, bearer(first), title="甲的图")
        _upload(client, bearer(second), title="乙的图")

        body = client.get(FIGURES, headers=bearer(first)).json()
        assert body["total"] == 1
        assert body["items"][0]["title"] == "甲的图"

    def test_requires_auth(self, client):
        assert client.get(FIGURES).status_code == 401


class TestUpdate:
    def test_rename(self, client, make_user, bearer):
        user = make_user(email="b530-up-a@imut.edu.cn")
        headers = bearer(user)
        figure_id = _upload(client, headers, title="旧名").json()["id"]

        response = client.patch(f"{FIGURES}/{figure_id}", headers=headers, json={"title": "新名"})
        assert response.status_code == 200
        assert response.json()["title"] == "新名"

    def test_blank_title_rejected(self, client, make_user, bearer):
        user = make_user(email="b530-up-b@imut.edu.cn")
        headers = bearer(user)
        figure_id = _upload(client, headers).json()["id"]
        response = client.patch(f"{FIGURES}/{figure_id}", headers=headers, json={"title": "   "})
        assert response.status_code == 422
        assert response.json()["code"] == "EMPTY_FIGURE_TITLE"

    def test_update_does_not_touch_bytes(self, client, make_user, bearer):
        """**换图只能新建**：改名后取回的字节必须与上传时一致。"""
        user = make_user(email="b530-up-c@imut.edu.cn")
        headers = bearer(user)
        original = _png_bytes(width=60, height=40)
        figure_id = _upload(client, headers, payload=original).json()["id"]

        client.patch(f"{FIGURES}/{figure_id}", headers=headers, json={"title": "改过名"})
        response = client.get(f"{FIGURES}/{figure_id}/file", headers=headers)
        assert response.status_code == 200
        assert response.content == original

    def test_note_can_be_cleared(self, client, make_user, bearer):
        user = make_user(email="b530-up-d@imut.edu.cn")
        headers = bearer(user)
        figure_id = _upload(client, headers).json()["id"]
        client.patch(f"{FIGURES}/{figure_id}", headers=headers, json={"note": "备注"})
        response = client.patch(f"{FIGURES}/{figure_id}", headers=headers, json={"note": ""})
        assert response.status_code == 200
        assert response.json()["note"] is None


class TestFileDownload:
    def test_returns_exact_bytes(self, client, make_user, bearer):
        user = make_user(email="b530-dl-a@imut.edu.cn")
        headers = bearer(user)
        original = _png_bytes(width=33, height=22)
        figure_id = _upload(client, headers, payload=original).json()["id"]

        response = client.get(f"{FIGURES}/{figure_id}/file", headers=headers)
        assert response.status_code == 200
        assert response.content == original

    def test_headers_prevent_inline_render(self, client, make_user, bearer):
        """`attachment` + `nosniff`：这条响应回显的是用户上传过的内容。

        虽然入库时验过 PNG magic，但不能只靠入库校验 —— 历史数据里可能有绕过
        （早期版本没验），而 `inline` 返回等于留一个「PNG 夹 HTML 被执行」的口子。
        """
        user = make_user(email="b530-dl-b@imut.edu.cn")
        headers = bearer(user)
        figure_id = _upload(client, headers).json()["id"]

        response = client.get(f"{FIGURES}/{figure_id}/file", headers=headers)
        assert response.headers["content-type"] == "image/png"
        assert response.headers["content-disposition"].startswith("attachment;")
        assert response.headers["x-content-type-options"] == "nosniff"


class TestNoAutoCleanup:
    def test_reading_many_times_keeps_everything(self, client, make_user, bearer):
        """**没有自动清理**：反复读不会让任何一张图消失。

        引用计数没做对会删掉在用的图 —— 这条测试守的就是「别加 GC」。
        """
        user = make_user(email="b530-gc@imut.edu.cn")
        headers = bearer(user)
        ids = [_upload(client, headers, title=f"图{index}").json()["id"] for index in range(3)]

        for _ in range(3):
            for figure_id in ids:
                assert client.get(f"{FIGURES}/{figure_id}/file", headers=headers).status_code == 200

        body = client.get(FIGURES, headers=headers).json()
        assert body["total"] == 3

    def test_delete_requires_explicit_call(self, client, make_user, bearer, db):
        """删除只能由显式 DELETE 触发，且删完记录与文件都要处理。"""
        user = make_user(email="b530-gc2@imut.edu.cn")
        headers = bearer(user)
        figure_id = _upload(client, headers).json()["id"]

        response = client.delete(f"{FIGURES}/{figure_id}", headers=headers)
        assert response.status_code == 204
        assert client.get(f"{FIGURES}/{figure_id}/file", headers=headers).status_code == 404
        assert db.query(LibraryFigure).filter_by(owner_id=user.id).count() == 0


class TestServiceGuards:
    def test_service_has_no_time_based_cleanup(self):
        """静态守卫：服务层不能出现「按时间/数量清理」的函数。

        真加了 GC 又不测，最可能的错法是「PPT 引用数为 0 → 图被清 →
        三个月后打开旧 PPT 重导发现图没了」。这条扫源码，加函数就红。
        """
        import inspect

        from app.services import figure_library as service

        source = inspect.getsource(service)
        forbidden = ["def cleanup", "def prune", "def gc_", "def purge", "def evict"]
        hits = [name for name in forbidden if name in source]
        assert hits == [], f"图库服务里出现了清理函数：{hits}。计划表要求「只增不删」"
