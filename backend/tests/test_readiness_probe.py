"""就绪探针里 `check_storage` 的行为约束（2026-11-27 交付前实测后补）。

## 为什么单独一个文件

`check_storage` 不是"存储适配器"的一部分（那是 `test_storage.py`），
它是**健康检查**的一部分，约束也完全不一样：存储适配器关心"写进去的东西对不对"，
探针只关心"目录能不能写、以及探针自己会不会留下痕迹"。

## 这两条测试挡的是什么

交付前实测发现：原实现用 `tempfile.mkstemp` + `unlink`，在 Windows 上
1 分钟内 14 次探针留下了 14 个空文件在 `backend/storage/`（业务数据目录），
同时把"删不掉"误判成"不可写"。

两条断言分别钉住「不积压」和「不误判」。
"""

from pathlib import Path

from app.core.readiness import _PROBE_NAME, check_storage


def test_repeated_calls_leave_exactly_one_nothing() -> None:
    """连调 10 次，目录里不留下任何探针文件。

    固定文件名的价值就在这条：即使 unlink 失败，也只是那**一个**文件留在原地，
    不会像 `mkstemp` 那样每次新增一个。原来的实现在 1 分钟内积了 14 个。
    """
    settings_dir = check_storage.__globals__["get_settings"]().storage_dir_path
    before = {p.name for p in Path(settings_dir).iterdir()}

    for _ in range(10):
        assert check_storage() is True

    after = {p.name for p in Path(settings_dir).iterdir()}
    assert after == before, f"探针留下了残留：{sorted(after - before)}"


def test_unlink_failure_still_reports_writable(monkeypatch) -> None:
    """删除失败**不能**被判成不可写。

    写成功已经证明目录可写；删除失败是另一个问题（Windows 上实时扫描会短暂
    持有刚创建的文件）。原实现把这两件事混在一个 try 里，于是偶发的删除失败
    会变成 `/readyz` 的 `storage: false` —— 演示现场健康检查忽红忽绿。
    """

    def boom(self: Path, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        raise PermissionError("模拟 Windows 实时扫描占用")

    monkeypatch.setattr(Path, "unlink", boom)
    assert check_storage() is True

    # 清理：这条测试之后必须真的把探针文件删掉，否则污染其他用例的目录快照
    monkeypatch.undo()
    probe = Path(check_storage.__globals__["get_settings"]().storage_dir_path) / _PROBE_NAME
    probe.unlink(missing_ok=True)


def test_probe_name_is_hidden_and_fixed() -> None:
    """探针文件名固定且以点开头 —— 不污染用户看到的文件列表。"""
    assert _PROBE_NAME.startswith(".")
    assert "*" not in _PROBE_NAME and "?" not in _PROBE_NAME
