"""实验记录的附件（B5-21）。

## 为什么另开一张表，而不复用 `document_attachments`

那张表的外键指向 `documents.id`，语义是「**文献**挂了一个文件」。
实验记录的附件是「**我做的这次实验**的原始数据」——
两者的归属对象、生命周期、权限口径都不同：

- 文献附件随文献走（删文献 → 附件失去意义）；
- 实验附件随记录走（删记录 → 必须有入口能整批清掉）。

把它们塞进一张表要加一个「归属类型」判别列，于是每次查附件都要 `
where kind='document' / where kind='record'` —— 那正是本项目在 `document_notes`
上避免过的做法。

## 为什么不复用 `/pdf_images/{key}` 取文件（安全红线）

那个端点是**内联**返回（`media_type` 由文件后缀推断）。实验附件里有 `.csv`、
`.txt`、`.zip` —— 用户传一个叫「数据.csv」的 HTML 文件，浏览器会按 `text/html`
**当页面渲染**，里面的 `<script>` 就在本站域下执行了。这是存储型 XSS，
而攻击者只需要能上传一个附件。

所以附件必须走独立端点：`Content-Disposition: attachment`（强制下载、不渲染）
加上 `X-Content-Type-Options: nosniff`（禁止浏览器猜类型）与固定
`application/octet-stream`。三条缺一条都可能被绕过。

## `.zip` 只存不解压

用户传压缩包是合理的（一组原始数据）。但**服务端永远不解压它**：
解压会引入 zip-slip（`../../` 路径穿越）、符号链接、以及 zip bomb。
这里只做一件事：读中央目录（**不解压任何数据**）判断它是不是炸弹。

判断口径写在 `_check_zip_safety` 里，包含「总解压体积」与「压缩比」两条 ——
只看其中一条都会漏：高压缩比的小炸弹（1 MB → 2 GB）需要体积上限，
而体积不大但比例极端的（100 KB → 100 MB）需要比例上限。
"""

from __future__ import annotations

import logging
import uuid
import zipfile
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.experiment import ExperimentRecord
from app.models.experiment_attachment import ExperimentAttachment
from app.models.user import User
from app.services import experiment as experiment_service
from app.services import storage

logger = logging.getLogger(__name__)

#: 允许的扩展名。**白名单**而不是黑名单 —— 黑名单永远漏一个。
#:
#: 为什么不收 `.html` / `.svg` / `.js`：它们能在浏览器里执行。
#: 虽然本模块的下载端点已经强制 `attachment` + `nosniff`，
#: 但白名单是第一道闸：收了它们，任何一处将来改了 header 都会立刻变成 XSS。
ALLOWED_SUFFIXES = frozenset({".csv", ".xlsx", ".pdf", ".txt", ".zip"})

#: 单文件上限 50 MB。与文献 PDF 同档：实验原始数据（csv/xlsx）很少超过它，
#: 而「传一个 800 MB 的原始采集包」应该有别的去处（网盘 + 备注链接）。
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024

#: 一条记录最多挂多少个。前端一次列全部，无上限会让详情接口变慢。
MAX_ATTACHMENTS_PER_RECORD = 20

#: zip 解压后的总体积上限（500 MB）。超过即判定为炸弹。
MAX_ZIP_UNCOMPRESSED = 500 * 1024 * 1024

#: zip 压缩比上限。50 MB 压成 100 KB（比例 500:1）这种一定是炸弹或全是空数据。
MAX_ZIP_RATIO = 100

#: 扩展名 → 展示用的类型名。**不参与校验**，只是给前端一个中文标签，
#: 免得前端再维护一份映射（两份映射一定会分叉）。
KIND_BY_SUFFIX = {
    ".csv": "数据表",
    ".xlsx": "表格",
    ".pdf": "PDF",
    ".txt": "文本",
    ".zip": "压缩包",
}


def attachments_prefix(record_id: uuid.UUID) -> str:
    """该记录的附件存储前缀。删记录时按它整目录清理（与图表同构）。"""
    return f"experiment-attachments/{record_id}"


def clear_attachments(db: Session, record_id: uuid.UUID) -> int:
    """删掉该记录的全部附件**文件**，返回清理数量。

    ## 行交给数据库的 `ondelete="CASCADE"`，这里只清磁盘

    2026-12-07 实测：先 `db.delete(row)` 再 `db.delete(record)`，commit 时
    SQLAlchemy 会先删 record → 数据库 CASCADE 已把附件行删掉 →
    紧接着它自己那条 DELETE 匹配到 0 行，抛
    `SAWarning: DELETE statement ... expected to delete 1 row(s); 0 were matched`。
    功能上没坏，但那是一条每次删记录都会出现的假警报，会把真问题的日志淹掉。

    磁盘文件不归数据库管，所以这一半**必须**在 Python 里做：
    文件按 `experiment-attachments/{record_id}/` 分层存，记录删了之后
    它们再没有任何入口能访问到。
    """
    removed = storage.delete_tree(attachments_prefix(record_id))
    rows = db.scalar(
        select(func.count())
        .select_from(ExperimentAttachment)
        .where(ExperimentAttachment.record_id == record_id)
    )
    return removed or int(rows or 0)


def list_attachments(db: Session, record_id: uuid.UUID) -> list[ExperimentAttachment]:
    """某条记录的附件，按上传时间正序（先传的在上，符合「原始数据在前」的直觉）。"""
    return list(
        db.scalars(
            select(ExperimentAttachment)
            .where(ExperimentAttachment.record_id == record_id)
            .order_by(ExperimentAttachment.created_at.asc())
        ).all()
    )


def _check_zip_safety(path: Path) -> None:
    """判断一个已落盘的 zip 是不是炸弹。**只读中央目录，不解压任何字节。**

    ## 为什么分两条判据

    - **总解压体积**：挡住「小文件炸出几个 G」。压缩比可以很低（比如全零数据
      用 store 方式打包），但体积仍然巨大。
    - **压缩比**：挡住「100 KB 解出 100 MB」这种。它的绝对体积不吓人，
      但一旦有人真的解压就会吃满内存/磁盘。

    只看其中一条都会漏掉另一类。

    ## 为什么用 `zipfile` 而不是自己读字节

    `ZipFile.infolist()` 只解析**中央目录**（文件尾部的一张表），
    不解压任何 member。这是标准库里唯一「读结构不读内容」的入口。
    """
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise ApiError(
            400, "ATTACHMENT_BAD_ZIP", "这个文件不是有效的 zip 压缩包"
        ) from exc

    total_uncompressed = sum(info.file_size for info in infos)
    if total_uncompressed > MAX_ZIP_UNCOMPRESSED:
        raise ApiError(
            400,
            "ATTACHMENT_ZIP_TOO_LARGE",
            f"压缩包解开后约 {total_uncompressed // (1024 * 1024)} MB，"
            f"超过 {MAX_ZIP_UNCOMPRESSED // (1024 * 1024)} MB 上限",
        )

    compressed = path.stat().st_size
    if compressed > 0 and total_uncompressed / compressed > MAX_ZIP_RATIO:
        raise ApiError(
            400,
            "ATTACHMENT_ZIP_SUSPICIOUS",
            f"压缩比 {total_uncompressed // max(1, compressed)}:1 异常，"
            "疑似压缩炸弹，已拒绝",
        )


def add_attachment(
    db: Session,
    *,
    user: User,
    record_id: uuid.UUID,
    stream: BinaryIO,
    filename: str,
    content_type: str | None = None,
) -> ExperimentAttachment:
    """给实验记录挂一个附件。

    ## 校验顺序（不能换）

    1. **权限**：越权一律 404，不泄露记录是否存在；
    2. **扩展名**：白名单；
    3. **数量**：上限；
    4. **落盘**（流式，同时校验大小）；
    5. **zip 安全检查**（此时才有文件路径可读中央目录）。

    反过来会让越权请求也能写文件、让一个炸弹先占满磁盘再被拒。
    任何一步失败都要把已落盘的文件删掉 —— 留个非法文件比报错更糟。
    """
    record = experiment_service.get_record(db, user=user, record_id=record_id)

    safe_name = (filename or "").strip() or "未命名文件"
    suffix = Path(safe_name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        allowed = " / ".join(sorted(ALLOWED_SUFFIXES))
        raise ApiError(
            415,
            "UNSUPPORTED_ATTACHMENT_TYPE",
            f"仅支持 {allowed}，收到的是「{suffix or '无扩展名'}」",
        )

    existing = list_attachments(db, record_id)
    if len(existing) >= MAX_ATTACHMENTS_PER_RECORD:
        raise ApiError(
            400,
            "TOO_MANY_ATTACHMENTS",
            f"一条记录最多 {MAX_ATTACHMENTS_PER_RECORD} 个附件，请先删掉不需要的",
        )

    try:
        stored = storage.save_stream(
            stream,
            filename=safe_name,
            owner_id=user.id,
            max_bytes=MAX_ATTACHMENT_BYTES,
            prefix=attachments_prefix(record_id),
        )
    except storage.FileTooLargeError as exc:
        raise ApiError(413, "ATTACHMENT_TOO_LARGE", f"附件超过 50 MB 限制：{exc}") from exc
    except storage.StorageError as exc:
        raise ApiError(500, "STORAGE_FAILED", f"附件保存失败：{exc}") from exc

    if stored.size == 0:
        # 空文件已落盘，先删掉再报错，不留孤儿
        storage.delete(stored.key)
        raise ApiError(400, "ATTACHMENT_EMPTY", "文件是空的")

    if suffix == ".zip":
        try:
            _check_zip_safety(storage.resolve(stored.key))
        except ApiError:
            # 炸弹/坏包：删掉刚落的文件再抛，否则磁盘上会攒下一堆被拒的文件
            storage.delete(stored.key)
            raise

    row = ExperimentAttachment(
        record_id=record.id,
        owner_id=user.id,
        file_key=stored.key,
        filename=stored.name,
        size=stored.size,
        content_type=(content_type or None),
        kind=KIND_BY_SUFFIX.get(suffix, "文件"),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info(
        "实验记录 %s 追加附件 id=%s suffix=%s size=%s",
        record_id,
        row.id,
        suffix,
        stored.size,
    )
    return row


def get_attachment(
    db: Session, *, user: User, record_id: uuid.UUID, attachment_id: uuid.UUID
) -> ExperimentAttachment:
    """取一条附件（**写**路径：严格 owner，连 admin 也不例外）。

    `record_id` 必须一起给：只用 `attachment_id` 查会让「换个 record_id 再试」
    绕过归属判断 —— 附件必须同时属于**这条记录**与**这个人**。

    ## ⚠ 这里必须保持 `get_record`，不要改成 `get_visible_record`

    2026-12-09 审阅时**差点改错**：`get_record` 的 docstring 写着
    「读路径请用 `get_visible_record`」，看起来这个函数也该换。但它的
    真正用途是 —— **`delete_attachment` 用它做删除前的归属校验**：

        delete_attachment → get_attachment → get_record（严格 owner）

    换成 `get_visible_record` 会让 **admin 获得删除别人附件的权限**。
    也就是说：这处"看起来像读路径"的调用，实际服务于写路径。

    **下载端点不用这个函数** —— `api/v1/experiments.py` 的
    `download_attachment`（`def` 在文件靠后，别记行号，行号会漂）自己实现了
    读口径，用的是 `service.get_visible_record`，所以下载本来就是对的。
    也就是说同一个 `attachment_id`，**下载可以跨用户（admin），删除不行**。

    教训：判断该用哪个函数，看**调用链最终执行的是读还是写**，
    不能看函数名像不像读。
    """
    record = experiment_service.get_record(db, user=user, record_id=record_id)
    row = db.get(ExperimentAttachment, attachment_id)
    if row is None or row.record_id != record.id:
        raise ApiError(404, "ATTACHMENT_NOT_FOUND", "附件不存在")
    return row


def delete_attachment(
    db: Session, *, user: User, record_id: uuid.UUID, attachment_id: uuid.UUID
) -> None:
    """删一条附件：先删行，再删文件。

    顺序不能反。反过来的话「删文件成功、删行失败」会留下一条指向不存在文件的记录，
    用户点下载得到 404，而列表里还挂着它。
    """
    row = get_attachment(db, user=user, record_id=record_id, attachment_id=attachment_id)
    key = row.file_key
    db.delete(row)
    db.commit()
    storage.delete(key)
    logger.info("删除实验附件 id=%s key=%s", attachment_id, key)


def file_path_of(row: ExperimentAttachment) -> Path:
    """附件在磁盘上的绝对路径（下载端点用）。"""
    return storage.resolve(row.file_key)
