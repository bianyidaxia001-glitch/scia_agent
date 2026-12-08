"""PPT 真嵌图的**接口链路**测试（B5-27 + A 类修复）。

## 为什么单独一个文件

`test_ppt_outline.py` 测的是 service 层：`build_outline_pptx(figures=[storage_key])`。
那是「后端能不能嵌图」，2026-12-08 已达标。

**没测到的是「前端能不能嵌图」** —— `FigureBrief` 不暴露 `file_key`，
前端拿不到存储键，于是 `PptOutlinePayload` 干脆不带 `figures`。
后端能力真实、测试全绿、界面上永远没有图，这正是本项目反复出现的
「做了但接不上」。

所以这个文件守的是**接口契约**：

1. `figures` 收的是**图库 id**，不是存储键；
2. 别人的图 / 已删的图 → **跳过 + 提示**，不让整份 PPT 失败；
3. 真传给接口之后，读回 pptx 里 `MSO_SHAPE_TYPE.PICTURE` 确实是 1 张。
"""

from __future__ import annotations

import io
import urllib.parse

import pytest

from app.models.library_figure import LibraryFigure

OUTLINE_ENDPOINT = "/api/v1/achievements/ppt/outline"
FIGURES = "/api/v1/figures"


def _png_bytes(width: int = 800, height: int = 500) -> bytes:
    pillow = pytest.importorskip("PIL.Image", reason="未安装 Pillow")
    image = pillow.new("RGB", (width, height), (120, 160, 220))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _seed_figure(db, owner, *, title: str = "孔隙率曲线"):
    """用真实上传通道建一张图库记录，返回 id。

    走 `save_stream` 而不是手写 `file_key`：手写键要自己保证文件真的落盘，
    否则「记录指向不存在的文件」会让断言假通过（缺图也会走跳过分支）。
    """
    from app.services import storage

    stored = storage.save_stream(
        io.BytesIO(_png_bytes()),
        filename="a.png",
        owner_id=owner.id,
        max_bytes=5 * 1024 * 1024,
    )
    figure = LibraryFigure(
        owner_id=owner.id,
        title=title,
        source="chart",
        filename="a.png",
        size=len(_png_bytes()),
        width=800,
        height=500,
        dpi=300,
        file_key=stored.key,
    )
    db.add(figure)
    db.commit()
    db.refresh(figure)
    return figure.id


def _pictures(content: bytes):
    pytest.importorskip("pptx", reason="未安装 python-pptx")
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(io.BytesIO(content))
    return [
        shape
        for slide in prs.slides
        for shape in slide.shapes
        if shape.shape_type == MSO_SHAPE_TYPE.PICTURE
    ]


def _hints(resp) -> str:
    raw = resp.headers.get("X-Ppt-Hints") or ""
    return urllib.parse.unquote(raw)


def test_figure_id_from_own_library_is_embedded(client, bearer, make_user, db):
    """自己图库里的图 id → pptx 里真的多一张图片。"""
    user = make_user(email="pptfig@x.edu.cn")
    figure_id = _seed_figure(db, user)

    resp = client.post(
        OUTLINE_ENDPOINT,
        json={
            "title": "嵌图链路",
            "outline": "# 主要结果\n- 图1 孔隙率随激光功率的变化\n- 一句补充",
            "figures": [str(figure_id)],
        },
        headers=bearer(user),
    )
    assert resp.status_code == 200, resp.text
    assert len(_pictures(resp.content)) == 1, "图库 id 没有被解析成可嵌入的文件"


def test_foreign_figure_is_skipped_with_hint(client, bearer, make_user, db):
    """别人的图：跳过 + 提示，**不 404**。

    少一张是缺图，失败是没结果 —— 8 张图里 1 张被删不该让整份下不来。
    """
    owner = make_user(email="fig-owner@x.edu.cn")
    other = make_user(email="fig-other@x.edu.cn")
    figure_id = _seed_figure(db, owner)

    resp = client.post(
        OUTLINE_ENDPOINT,
        json={
            "title": "越权",
            "outline": "# 结果\n- 图1 别人的图",
            "figures": [str(figure_id)],
        },
        headers=bearer(other),
    )
    assert resp.status_code == 200, "不该因为一张图拿不到就整单失败"
    assert _pictures(resp.content) == []
    assert "不在你的图库" in _hints(resp)


def test_unknown_figure_id_is_skipped(client, bearer, make_user):
    """不存在的 id：同样跳过 + 提示，不 500。"""
    user = make_user(email="pptghost@x.edu.cn")
    resp = client.post(
        OUTLINE_ENDPOINT,
        json={
            "title": "幽灵图",
            "outline": "# 结果\n- 图1 不存在的图",
            "figures": ["00000000-0000-4000-8000-000000000000"],
        },
        headers=bearer(user),
    )
    assert resp.status_code == 200
    assert "不在你的图库" in _hints(resp)


def test_non_uuid_figure_is_rejected_early(client, bearer, make_user):
    """传存储键（旧口径）会被 422 挡住，而不是悄悄当成 id 忽略。

    这条守着「契约是 id」：如果允许字符串，前端传 `figures/a.png` 也会 200，
    然后用户看到「导出成功但没有图」，而真正的原因永远查不到。
    """
    user = make_user(email="pptkey@x.edu.cn")
    resp = client.post(
        OUTLINE_ENDPOINT,
        json={
            "title": "旧口径",
            "outline": "# 结果\n- 图1 用存储键",
            "figures": ["figures/a.png"],
        },
        headers=bearer(user),
    )
    assert resp.status_code == 422
