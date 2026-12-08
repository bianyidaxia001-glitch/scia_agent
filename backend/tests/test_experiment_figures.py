"""实验图表的上传 / 删除 / 随记录清理（菜单 #6 左栏）。

三条最容易静默出错的约束，各钉一条用例：
1. **越权不能写文件**：先验权限再落盘，否则别人的记录也能被塞文件；
2. **删记录必须清磁盘**：图表按 record_id 分层就是为了这一步，
   漏了会像早先的 pdf-images 一样无限堆积；
3. **清理失败不能阻断删除**：磁盘出错时数据库记录仍要删掉。

图片用 Pillow 现造，不依赖外部素材。
"""

from __future__ import annotations

import io
import uuid

import pytest


def _png_bytes(color: tuple[int, int, int] = (180, 205, 240)) -> bytes:
    """造一张极小的合法 PNG。"""
    pillow = pytest.importorskip("PIL.Image", reason="未安装 Pillow，跳过图表用例")
    buf = io.BytesIO()
    pillow.new("RGB", (40, 30), color).save(buf, format="PNG")
    return buf.getvalue()


def _create_record(client, bearer, user, title: str = "图表上传测试") -> str:
    r = client.post(
        "/api/v1/experiment-records",
        json={"title": title, "status": "finished", "metrics": []},
        headers=bearer(user),
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _figure_dir(record_id: str):
    from app.services import storage
    from app.services.experiment_figure import figures_prefix

    return storage.resolve(figures_prefix(uuid.UUID(record_id)))


def _upload(client, bearer, user, record_id: str, name: str = "fig.png", data: bytes | None = None):
    return client.post(
        f"/api/v1/experiment-records/{record_id}/figures",
        files={"file": (name, data if data is not None else _png_bytes(), "image/png")},
        headers=bearer(user),
    )


# ---------------- 上传 ----------------


def test_upload_requires_login(client) -> None:
    r = client.post(
        f"/api/v1/experiment-records/{uuid.uuid4()}/figures",
        files={"file": ("a.png", _png_bytes(), "image/png")},
    )
    assert r.status_code == 401


def test_upload_appends_ref_and_writes_file(client, make_user, bearer) -> None:
    user = make_user(email="fig1@imut.edu.cn")
    record_id = _create_record(client, bearer, user)

    r = _upload(client, bearer, user, record_id, name="金相照片.png")

    assert r.status_code == 200, r.text
    refs = r.json()["figure_refs"]
    assert len(refs) == 1
    ref = refs[0]
    # 只存 key / name / size，不存完整 URL（换部署前缀会失效）
    # B5-23 起多了 `derived_from`（追溯链）。断言「至少含这三个」而不是
    # 「恰好等于」—— 后者每加一个元数据字段就要改一次测试，
    # 而这条用例真正要守的是「引用里存了能定位文件的三件套」。
    assert {"key", "name", "size"} <= set(ref)
    assert ref["key"].startswith(f"experiment-figures/{record_id}/")
    assert ref["name"] == "金相照片.png"
    assert ref["size"] > 0
    # 磁盘上确实有文件
    assert _figure_dir(record_id).is_dir()


def test_upload_rejects_non_image(client, make_user, bearer) -> None:
    """SVG 也被拒——它可以内嵌 script，当图片直接返回有 XSS 风险。"""
    user = make_user(email="fig2@imut.edu.cn")
    record_id = _create_record(client, bearer, user)

    r = _upload(client, bearer, user, record_id, name="恶意.svg", data=b"<svg/>")

    assert r.status_code == 415
    assert r.json()["code"] == "UNSUPPORTED_IMAGE_TYPE"


def test_upload_rejects_others_record(client, make_user, bearer) -> None:
    """越权必须是 404，且**不能落盘**——先验权限再写文件。"""
    owner = make_user(email="fig3owner@imut.edu.cn")
    other = make_user(email="fig3other@imut.edu.cn")
    record_id = _create_record(client, bearer, owner)

    r = _upload(client, bearer, other, record_id)

    assert r.status_code == 404
    assert not _figure_dir(record_id).exists(), "越权请求不应在磁盘留下任何文件"


def test_upload_respects_count_limit(client, make_user, bearer) -> None:
    from app.services.experiment_figure import MAX_FIGURES_PER_RECORD

    user = make_user(email="fig4@imut.edu.cn")
    record_id = _create_record(client, bearer, user)

    for i in range(MAX_FIGURES_PER_RECORD):
        ok = _upload(client, bearer, user, record_id, name=f"f{i}.png")
        assert ok.status_code == 200, f"第 {i + 1} 张应成功：{ok.text}"

    over = _upload(client, bearer, user, record_id, name="over.png")
    assert over.status_code == 400
    assert over.json()["code"] == "TOO_MANY_FIGURES"


# ---------------- 删除单张 ----------------


def test_delete_figure_removes_ref_and_file(client, make_user, bearer) -> None:
    user = make_user(email="fig5@imut.edu.cn")
    record_id = _create_record(client, bearer, user)
    uploaded = _upload(client, bearer, user, record_id).json()
    key = uploaded["figure_refs"][0]["key"]

    r = client.delete(
        f"/api/v1/experiment-records/{record_id}/figures",
        params={"key": key},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    assert r.json()["figure_refs"] == []
    from app.services import storage

    assert not storage.resolve(key).exists(), "删除后磁盘文件应一并清理"


def test_delete_figure_unknown_key_returns_404(client, make_user, bearer) -> None:
    user = make_user(email="fig6@imut.edu.cn")
    record_id = _create_record(client, bearer, user)

    r = client.delete(
        f"/api/v1/experiment-records/{record_id}/figures",
        params={"key": "experiment-figures/nobody/none.png"},
        headers=bearer(user),
    )

    assert r.status_code == 404
    assert r.json()["code"] == "FIGURE_NOT_FOUND"


def test_cannot_delete_figure_of_another_record(client, make_user, bearer) -> None:
    """拿 A 记录的 key 去删 B 记录，必须被拒——否则等于能跨记录删文件。"""
    user = make_user(email="fig7@imut.edu.cn")
    record_a = _create_record(client, bearer, user, title="记录 A")
    record_b = _create_record(client, bearer, user, title="记录 B")
    key_a = _upload(client, bearer, user, record_a).json()["figure_refs"][0]["key"]

    r = client.delete(
        f"/api/v1/experiment-records/{record_b}/figures",
        params={"key": key_a},
        headers=bearer(user),
    )

    assert r.status_code == 404
    from app.services import storage

    assert storage.resolve(key_a).exists(), "跨记录删除不应真的删掉文件"


# ---------------- 随记录清理 ----------------


def test_delete_record_clears_figure_files(client, make_user, bearer) -> None:
    """删实验记录时，它挂的图表文件必须一起清掉。

    针对早先 pdf-images 那种「只删主记录、附件永远留在磁盘」的缺陷。
    """
    user = make_user(email="fig8@imut.edu.cn")
    record_id = _create_record(client, bearer, user)
    _upload(client, bearer, user, record_id)
    _upload(client, bearer, user, record_id, name="second.jpg", data=_png_bytes((250, 200, 200)))
    image_dir = _figure_dir(record_id)
    assert image_dir.is_dir(), "前置条件：图表已生成"

    r = client.delete(f"/api/v1/experiment-records/{record_id}", headers=bearer(user))

    assert r.status_code == 200
    assert not image_dir.exists(), "删记录后图表目录应被清理，否则磁盘会无限堆积"


def test_delete_record_without_figures_is_fine(client, make_user, bearer) -> None:
    """从没传过图的记录也能正常删除（目录不存在不该报错）。"""
    user = make_user(email="fig9@imut.edu.cn")
    record_id = _create_record(client, bearer, user)

    r = client.delete(f"/api/v1/experiment-records/{record_id}", headers=bearer(user))

    assert r.status_code == 200


def test_delete_record_survives_cleanup_failure(
    client, db, make_user, bearer, monkeypatch
) -> None:
    """磁盘清理失败时，记录本身仍必须删成功。

    与 pdf-images 那边同样的教训：把清理异常冒出去，用户看到的是
    「删不掉」并反复重试，而数据库里其实还留着。
    """
    user = make_user(email="fig10@imut.edu.cn")
    record_id = _create_record(client, bearer, user)
    _upload(client, bearer, user, record_id)

    def boom(record_uuid):
        raise SystemExit(1)

    monkeypatch.setattr("app.services.experiment_figure.clear_figures", boom)

    r = client.delete(f"/api/v1/experiment-records/{record_id}", headers=bearer(user))

    assert r.status_code == 200, "清理失败不应让删除记录变成 500"
    from app.models.experiment import ExperimentRecord
    from sqlalchemy import text as sql_text

    # 同 pdf_tools：expunge 后 get 才真正回库查（expire_all 会抛 ObjectDeletedError）
    record_obj = db.get(ExperimentRecord, uuid.UUID(record_id))
    if record_obj is not None:
        db.expunge(record_obj)
    assert db.get(ExperimentRecord, uuid.UUID(record_id)) is None
    remaining = db.execute(
        sql_text("SELECT COUNT(*) FROM experiment_records WHERE id = :rid"),
        {"rid": uuid.UUID(record_id).hex},
    ).scalar()
    assert remaining == 0
