"""文献库存量统计端点的用例（A4 比例条 + 起步线的数据来源）。

统计口径四条：总数按可见范围、有全文只算带 PDF 的、星标单独计数、
`mine` 只算自己导入的。前三条服务于比例条，`mine` 服务于新账号的起步判断。
"""

from sqlalchemy import select

from app.models.document import Document

STATS = "/api/v1/library/documents/stats"


def test_empty_library_returns_zeros(client, db, make_user, bearer) -> None:
    """空库返回四个 0，不是 404、也不是 null。"""
    user = make_user()

    r = client.get(STATS, headers=bearer(user))

    assert r.status_code == 200
    assert r.json() == {"total": 0, "with_file": 0, "starred": 0, "mine": 0}


def test_mine_excludes_visible_but_not_owned(
    client, db, make_user, bearer, make_document
) -> None:
    """`mine` 只算自己导入的：别人 team / public 的文献能看见，但不能算「我的」。

    这条是新账号起步线的守门员。演示库里 81 篇 team + 3 篇 public，
    如果 `mine` 跟着可见范围走，一个什么都没做的新号会被算成「已有 85 篇」，
    起步提示就永远不出现 —— 而那正是它唯一该出现的场合。
    """
    a = make_user(email="mine-a@imut.edu.cn")
    b = make_user(email="mine-b@imut.edu.cn")
    make_document(owner=a, title="A 自己的一篇")
    make_document(owner=b, title="B 的团队文献", visibility="team")
    make_document(owner=b, title="B 的公开文献", visibility="public")

    body = client.get(STATS, headers=bearer(a)).json()

    # 三篇都看得见，但只有一篇是自己导入的
    assert body["total"] == 3
    assert body["mine"] == 1


def test_total_respects_visibility(client, db, make_user, bearer, make_document) -> None:
    """总数只算自己可见的：A 有 2 篇、B 有 1 篇，A 查出来必须是 2。

    这条是可见性回归的守门员 —— 统计走的是和列表同一个
    `visible_condition`，如果哪天有人给统计单独写查询，这里会先炸。
    """
    a = make_user(email="stats-a@imut.edu.cn")
    b = make_user(email="stats-b@imut.edu.cn")
    make_document(owner=a, title="A 的第一篇")
    make_document(owner=a, title="A 的第二篇")
    make_document(owner=b, title="B 的文献")

    body = client.get(STATS, headers=bearer(a)).json()

    assert body["total"] == 2


def test_with_file_counts_only_documents_having_pdf(
    client, db, make_user, bearer, make_document
) -> None:
    """「有全文」= `file_key` 非空，没挂 PDF 的不算。

    比例条画的正是这个数 —— 它回答「这 202 篇里有多少**能直接读**」，
    如果把没 PDF 的也算进去，条会恒满，那就失去意义了。

    ## 2026-12-09 判据从 `file_name` 改为 `file_key`

    原用例只设 `file_name` 就期望 `with_file == 1`，但它的 docstring 写的是
    「能直接读」。**读文件时 `storage.resolve()` 要的是 `file_key`** ——
    只有文件名的条目点进去会 404 `FILE_NOT_AVAILABLE`。

    也就是说原用例测的是一个自相矛盾的定义（名字有就算能读）。
    现在三处口径统一到 `file_key`：本接口 / `has_file` 筛选 / 读取端点。
    """
    user = make_user()
    make_document(owner=user, title="有 PDF 的")
    make_document(owner=user, title="没 PDF 的")
    doc = db.scalars(select(Document).where(Document.title == "有 PDF 的")).one()
    doc.file_key = "files/paper.pdf"
    doc.file_name = "paper.pdf"
    db.commit()

    body = client.get(STATS, headers=bearer(user)).json()

    assert body["total"] == 2
    assert body["with_file"] == 1


def test_with_file_ignores_name_without_key(
    client, db, make_user, bearer, make_document
) -> None:
    """只有 `file_name`、没有 `file_key` 的不算「有全文」。

    这种条目点开会 404（`get_document_file` 检查的是 `file_key`），
    把它算进「可读全文」就是骗用户。
    """
    user = make_user()
    make_document(owner=user, title="只有名字的")
    doc = db.scalars(select(Document).where(Document.title == "只有名字的")).one()
    doc.file_name = "paper.pdf"   # 有名字
    doc.file_key = None           # 但没有可解析的 key
    db.commit()

    body = client.get(STATS, headers=bearer(user)).json()
    assert body["with_file"] == 0


def test_starred_counted_separately(client, db, make_user, bearer, make_document) -> None:
    """星标单独计数，且不影响 total。"""
    user = make_user()
    make_document(owner=user, title="星标篇")
    make_document(owner=user, title="普通篇")
    doc = db.scalars(select(Document).where(Document.title == "星标篇")).one()
    doc.is_starred = True
    db.commit()

    body = client.get(STATS, headers=bearer(user)).json()

    assert body["starred"] == 1
    assert body["total"] == 2


def test_stats_ignores_list_filters(client, db, make_user, bearer, make_document) -> None:
    """带上搜索参数也不影响统计：比例条永远说全库存量。

    它和列表是两个用途 —— 列表是「现在筛出来的」，比例条是「我一共有多少」。
    如果统计跟着筛选走，条会在搜索时突然变空，看起来像数据丢了。
    """
    user = make_user()
    make_document(owner=user, title="金融论文")
    make_document(owner=user, title="材料论文")

    body = client.get(f"{STATS}?q=金融", headers=bearer(user)).json()

    assert body["total"] == 2


def test_stats_requires_auth(client) -> None:
    """未登录不能看统计 —— 它按用户可见范围算，没有匿名版本。"""
    r = client.get(STATS)

    assert r.status_code == 401
