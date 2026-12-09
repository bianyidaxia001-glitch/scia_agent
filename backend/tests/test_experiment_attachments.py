"""实验记录附件（B5-21）：白名单、大小、强制下载、zip 炸弹。

## 这一层守的是安全边界，不是功能

附件是**唯一允许用户往服务端塞任意二进制**的入口（图表只收 png/jpg/webp）。
一条漏网就是存储型 XSS 或磁盘被打满，而在 UI 上完全看不出来：

1. **`.csv` 里其实是 HTML** —— 若复用内联端点，浏览器会当页面渲染，`<script>` 执行；
2. **`.zip` 是炸弹** —— 50 MB 上传、解开 4 GB，磁盘写满而请求"成功"；
3. **上传被拒后文件还在磁盘上** —— 越传越多的孤儿文件，没人知道该删；
4. **越权删别人的附件** —— 只按 `attachment_id` 查就能绕过。

所以每条判据都断言**具体的安全属性**（header 内容、磁盘是否残留、状态码），
而不是「接口返回 200」。
"""

from __future__ import annotations

import io
import uuid
import zipfile

import pytest

from app.models.user import UserRole
from app.services import experiment_attachment as service
from app.services.storage import get_settings


def _record(client, headers, title: str = "附件测试记录") -> str:
    r = client.post(
        "/api/v1/experiment-records",
        json={"title": title},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _upload(client, headers, record_id: str, data: bytes, name: str, ctype: str = "application/octet-stream"):
    return client.post(
        f"/api/v1/experiment-records/{record_id}/attachments",
        files={"file": (name, data, ctype)},
        headers=headers,
    )


# ---------------- 白名单 ----------------


@pytest.mark.parametrize("name", ["a.csv", "b.xlsx", "c.pdf", "d.txt", "e.zip"])
def test_allowed_suffixes_upload(client, make_user, bearer, name: str) -> None:
    """五种白名单文件都能传。zip 用最小合法包（不是炸弹）。"""
    user = make_user(email=f"att-ok-{name.split('.')[-1]}@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    if name.endswith(".zip"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("data.csv", "a,b\n1,2\n")
        data = buf.getvalue()
    else:
        data = b"hello attachment"

    r = _upload(client, headers, record_id, data, name)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["filename"] == name
    assert body["size"] == len(data)
    assert body["kind"]


@pytest.mark.parametrize("name", ["x.html", "x.svg", "x.js", "x.exe", "noext"])
def test_dangerous_suffixes_rejected(client, make_user, bearer, name: str) -> None:
    """HTML / SVG / JS 一律拒绝 —— 它们能在浏览器里执行。

    即便下载端点已经强制 attachment，白名单仍是第一道闸：
    收了它们，将来任何一处改了 header 都会立刻变成 XSS。
    """
    user = make_user(email=f"att-bad-{abs(hash(name)) % 10000}@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    r = _upload(client, headers, record_id, b"<script>alert(1)</script>", name)
    assert r.status_code == 415, r.text
    assert r.json()["code"] == "UNSUPPORTED_ATTACHMENT_TYPE"


def test_rejected_upload_leaves_no_file(client, make_user, bearer) -> None:
    """被拒的上传不能在磁盘上留下文件。

    「留个非法文件」比报错更糟：没人知道它该删，而它确实占了空间。
    """
    user = make_user(email="att-clean@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    before = set(get_settings().storage_dir_path.rglob("*"))
    _upload(client, headers, record_id, b"<html></html>", "evil.html")
    after = set(get_settings().storage_dir_path.rglob("*"))

    # 被拒的上传连目录都不该建出来
    created = {p for p in (after - before) if p.is_file()}
    assert created == set(), f"被拒的上传留下了文件：{created}"


# ---------------- 大小上限 ----------------


def test_empty_file_rejected(client, make_user, bearer) -> None:
    user = make_user(email="att-empty@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    r = _upload(client, headers, record_id, b"", "空的.csv")
    assert r.status_code == 400
    assert r.json()["code"] == "ATTACHMENT_EMPTY"


def test_oversize_file_rejected(client, make_user, bearer, monkeypatch) -> None:
    """超限拒绝。用 monkeypatch 把上限压到 1 KB，不真造 50 MB 文件。"""
    monkeypatch.setattr(service, "MAX_ATTACHMENT_BYTES", 1024)

    user = make_user(email="att-big@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    r = _upload(client, headers, record_id, b"x" * 2048, "大文件.csv")
    assert r.status_code == 413
    assert r.json()["code"] == "ATTACHMENT_TOO_LARGE"


def test_oversize_leaves_no_file(client, make_user, bearer, monkeypatch) -> None:
    """超限的文件在流式写入过程中就被删掉，不留在磁盘上。"""
    monkeypatch.setattr(service, "MAX_ATTACHMENT_BYTES", 1024)

    user = make_user(email="att-big-clean@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    before = {p for p in get_settings().storage_dir_path.rglob("*") if p.is_file()}
    _upload(client, headers, record_id, b"x" * 4096, "大文件.csv")
    after = {p for p in get_settings().storage_dir_path.rglob("*") if p.is_file()}

    assert after == before


def test_too_many_attachments_rejected(client, make_user, bearer, monkeypatch) -> None:
    monkeypatch.setattr(service, "MAX_ATTACHMENTS_PER_RECORD", 2)

    user = make_user(email="att-many@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    assert _upload(client, headers, record_id, b"a", "1.csv").status_code == 201
    assert _upload(client, headers, record_id, b"b", "2.csv").status_code == 201
    r = _upload(client, headers, record_id, b"c", "3.csv")
    assert r.status_code == 400
    assert r.json()["code"] == "TOO_MANY_ATTACHMENTS"


# ---------------- zip 炸弹 ----------------


def test_zip_bomb_by_size_rejected(client, make_user, bearer, monkeypatch) -> None:
    """解压体积超限即拒（monkeypatch 上限，不真造 500 MB）。"""
    monkeypatch.setattr(service, "MAX_ZIP_UNCOMPRESSED", 1024)

    user = make_user(email="att-bomb-size@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("big.txt", "x" * 5000)

    r = _upload(client, headers, record_id, buf.getvalue(), "bomb.zip")
    assert r.status_code == 400
    assert r.json()["code"] == "ATTACHMENT_ZIP_TOO_LARGE"


def test_zip_bomb_by_ratio_rejected(client, make_user, bearer) -> None:
    """压缩比极端即拒。1 MB 全零数据压成几 KB，比例远超 100:1。"""
    user = make_user(email="att-bomb-ratio@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("zeros.bin", b"\0" * (1024 * 1024))

    r = _upload(client, headers, record_id, buf.getvalue(), "zeros.zip")
    assert r.status_code == 400
    assert r.json()["code"] == "ATTACHMENT_ZIP_SUSPICIOUS"


def test_zip_bomb_leaves_no_file(client, make_user, bearer) -> None:
    """被判定为炸弹的 zip 必须删掉已落盘的文件。

    否则「上传 → 被拒 → 再上传」会一点点把磁盘填满，而每次请求都是 400。
    """
    user = make_user(email="att-bomb-clean@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("zeros.bin", b"\0" * (1024 * 1024))

    before = {p for p in get_settings().storage_dir_path.rglob("*") if p.is_file()}
    _upload(client, headers, record_id, buf.getvalue(), "zeros.zip")
    after = {p for p in get_settings().storage_dir_path.rglob("*") if p.is_file()}

    assert after == before


def test_fake_zip_rejected(client, make_user, bearer) -> None:
    """扩展名是 .zip 但不是有效包 —— 明确报「不是有效压缩包」，不 500。"""
    user = make_user(email="att-fake-zip@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    r = _upload(client, headers, record_id, b"not a zip at all", "fake.zip")
    assert r.status_code == 400
    assert r.json()["code"] == "ATTACHMENT_BAD_ZIP"


def test_normal_zip_passes(client, make_user, bearer) -> None:
    """正常的小压缩包要能过 —— 判据不能把所有 zip 都拒掉。"""
    user = make_user(email="att-normal-zip@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("readme.txt", "这是一个正常的压缩包")
        archive.writestr("data.csv", "a,b\n1,2\n3,4\n")

    r = _upload(client, headers, record_id, buf.getvalue(), "数据.zip")
    assert r.status_code == 201, r.text


# ---------------- 下载端点：三个 header ----------------


def test_download_headers_force_attachment(client, make_user, bearer) -> None:
    """下载响应必须是 `attachment` + `nosniff` + `octet-stream`，三条缺一不可。

    这是整个 B5-21 最重要的一条：缺了它们，一个叫「数据.csv」的 HTML
    就会在本站域下执行脚本。
    """
    user = make_user(email="att-dl@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)
    row = _upload(client, headers, record_id, b"a,b\n1,2\n", "数据.csv").json()

    r = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments/{row['id']}/file",
        headers=headers,
    )
    assert r.status_code == 200
    disposition = r.headers["content-disposition"]
    assert disposition.startswith("attachment;"), disposition
    assert "filename*=UTF-8''" in disposition
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-type"].startswith("application/octet-stream")
    assert r.content == b"a,b\n1,2\n"


def test_download_uses_original_filename(client, make_user, bearer) -> None:
    """下载到的是用户认得的原名，不是存储层的随机 hex 键。"""
    from urllib.parse import unquote

    user = make_user(email="att-dl-name@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)
    row = _upload(client, headers, record_id, b"x", "试验原始数据.csv").json()

    r = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments/{row['id']}/file",
        headers=headers,
    )
    assert "试验原始数据.csv" in unquote(r.headers["content-disposition"])


def test_download_rejects_path_in_filename(client, make_user, bearer) -> None:
    """filename 里塞路径成分时只留最后一段，不透传 `../`。"""
    from urllib.parse import unquote

    user = make_user(email="att-dl-trav@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)
    row = _upload(client, headers, record_id, b"x", "../../etc/passwd.csv").json()

    r = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments/{row['id']}/file",
        headers=headers,
    )
    assert r.status_code == 200
    name = unquote(r.headers["content-disposition"])
    assert ".." not in name
    assert "passwd.csv" in name


def test_download_missing_file_is_404(client, make_user, bearer) -> None:
    """磁盘文件被清理后要报「文件缺失」，不是 500。"""
    from app.services import storage

    user = make_user(email="att-dl-miss@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)
    row = _upload(client, headers, record_id, b"x", "a.csv").json()

    # 响应刻意不含存储键，所以按存储目录找那个唯一的文件删掉，模拟「磁盘被清理」
    target = next(iter(storage.get_settings().storage_dir_path.glob(
        f"experiment-attachments/{record_id}/*/*"
    )), None)
    assert target is not None
    target.unlink()

    r = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments/{row['id']}/file",
        headers=headers,
    )
    assert r.status_code == 404
    assert r.json()["code"] == "FILE_NOT_AVAILABLE"


# ---------------- 权限 ----------------


def test_list_only_own_record(client, make_user, bearer) -> None:
    owner = make_user(email="att-list-owner@imut.edu.cn")
    other = make_user(email="att-list-other@imut.edu.cn")
    record_id = _record(client, bearer(owner))
    _upload(client, bearer(owner), record_id, b"x", "a.csv")

    r = client.get(f"/api/v1/experiment-records/{record_id}/attachments", headers=bearer(other))
    assert r.status_code == 404


def test_admin_can_list_but_not_upload(client, make_user, bearer) -> None:
    """admin 能读别人的附件（列表口径），但**不能往别人记录里传**。"""
    from app.models.user import UserRole

    owner = make_user(email="att-admin-owner@imut.edu.cn")
    admin = make_user(email="att-admin@imut.edu.cn", role=UserRole.admin)
    record_id = _record(client, bearer(owner))
    _upload(client, bearer(owner), record_id, b"x", "a.csv")

    listed = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments", headers=bearer(admin)
    )
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    uploaded = _upload(client, bearer(admin), record_id, b"y", "b.csv")
    assert uploaded.status_code == 404


def test_cannot_delete_other_users_attachment(client, make_user, bearer) -> None:
    owner = make_user(email="att-del-owner@imut.edu.cn")
    other = make_user(email="att-del-other@imut.edu.cn")
    record_id = _record(client, bearer(owner))
    row = _upload(client, bearer(owner), record_id, b"x", "a.csv").json()

    r = client.delete(
        f"/api/v1/experiment-records/{record_id}/attachments/{row['id']}",
        headers=bearer(other),
    )
    assert r.status_code == 404

    # 仍能读出来（没有被悄悄删掉）
    still = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments", headers=bearer(owner)
    )
    assert len(still.json()) == 1


def test_attachment_from_other_record_is_404(client, make_user, bearer) -> None:
    """附件不属于这条记录时按不存在处理（换 record_id 不能越权）。"""
    user = make_user(email="att-cross@imut.edu.cn")
    headers = bearer(user)
    rec_a = _record(client, headers, "记录 A")
    rec_b = _record(client, headers, "记录 B")
    row = _upload(client, headers, rec_a, b"x", "a.csv").json()

    r = client.delete(
        f"/api/v1/experiment-records/{rec_b}/attachments/{row['id']}",
        headers=headers,
    )
    assert r.status_code == 404


# ---------------- 删除 ----------------


def test_delete_removes_row_and_file(client, make_user, bearer) -> None:
    from app.services import storage

    user = make_user(email="att-del@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)
    row = _upload(client, headers, record_id, b"x", "a.csv").json()

    folder = storage.get_settings().storage_dir_path / f"experiment-attachments/{record_id}"
    assert [p for p in folder.rglob("*") if p.is_file()], "上传后文件应存在"

    r = client.delete(
        f"/api/v1/experiment-records/{record_id}/attachments/{row['id']}", headers=headers
    )
    assert r.status_code == 200

    listed = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments", headers=headers
    )
    assert listed.json() == []
    # 只判文件：`rglob("*")` 连目录一起匹配，空目录残留是正常的（不值得为它加剪枝）
    assert not [p for p in folder.rglob("*") if p.is_file()], "删行后文件也该没了"


def test_delete_record_clears_attachment_files(client, make_user, bearer) -> None:
    """删实验记录要连附件文件一起清 —— 否则成为永远访问不到的孤儿。"""
    from app.services import storage

    user = make_user(email="att-del-rec@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)
    _upload(client, headers, record_id, b"x", "a.csv")

    folder = storage.get_settings().storage_dir_path / f"experiment-attachments/{record_id}"
    assert [p for p in folder.rglob("*") if p.is_file()]

    assert client.delete(f"/api/v1/experiment-records/{record_id}", headers=headers).status_code == 200
    assert not [p for p in folder.rglob("*") if p.is_file()]


def test_list_is_ordered_by_upload(client, make_user, bearer) -> None:
    user = make_user(email="att-order@imut.edu.cn")
    headers = bearer(user)
    record_id = _record(client, headers)
    for name in ("1.csv", "2.csv", "3.csv"):
        _upload(client, headers, record_id, b"x", name)

    rows = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments", headers=headers
    ).json()
    assert [row["filename"] for row in rows] == ["1.csv", "2.csv", "3.csv"]


def test_admin_cannot_delete_other_users_attachment(client, make_user, bearer) -> None:
    """admin 能**读**别人的附件，但**不能删** —— 读写边界不能一起放开。

    ## 这条守的是 2026-12-09 差点改错的地方

    审阅时看到 `experiment_attachment.get_attachment` 用了
    `experiment_service.get_record`（写路径），而那个函数的 docstring 写着
    「读路径请用 `get_visible_record`」，看起来像是漏改。

    **实际不是。** 这个函数的真实调用方是 `delete_attachment`：

        delete_attachment → get_attachment → get_record（严格 owner）

    改成 `get_visible_record` 会让 admin 获得**删除别人附件**的权限。

    而下载端点根本不走它（`api/v1/experiments.py` 自己实现了读口径），
    所以「下载 404」这个怀疑从一开始就不成立。

    这条用例用**接口层行为**把这个边界钉住：改错就会红。
    """
    owner = make_user(email="att-del-guard-owner@imut.edu.cn")
    admin = make_user(email="att-del-guard-admin@imut.edu.cn", role=UserRole.admin)
    record_id = _record(client, bearer(owner))
    row = _upload(client, bearer(owner), record_id, b"x", "a.csv").json()

    # 读：admin 可以（下载端点走 get_visible_record）
    got = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments/{row['id']}/file",
        headers=bearer(admin),
    )
    assert got.status_code == 200, "admin 应该能读别人的附件"

    # 写：admin 不可以（delete 走 get_record）
    deleted = client.delete(
        f"/api/v1/experiment-records/{record_id}/attachments/{row['id']}",
        headers=bearer(admin),
    )
    assert deleted.status_code == 404, "admin 不该能删别人的附件"

    # 附件还在
    still = client.get(
        f"/api/v1/experiment-records/{record_id}/attachments", headers=bearer(owner)
    )
    assert len(still.json()) == 1, "附件被误删了"
