"""关键词检索的文本处理（B3-10）。

## 为什么单独一个模块

文献库列表检索（`services/library.keyword_condition`）与全局搜索面板
（`services/global_search`）做的是同一件事：把用户输入塞进 `LIKE %…%`。
两边都需要先**转义通配符**，否则搜 `100%` 会变成「匹配任意内容」——
返回全库，而用户会以为「100% 真的出现了 200 次」这种结论。

原来只有 `global_search` 里有一份私有实现，文献库这一侧漏了。
抽到这里是为了两处共用一份：漏一处就是「同一个搜索框，搜百分号表现不同」。
"""

from __future__ import annotations


def escape_like(value: str) -> str:
    """转义 LIKE 的通配符（`\\` / `%` / `_`）。

    **反斜杠必须第一个替换**：先替换 `%` 会把反斜杠也当成普通字符，
    之后 `\\` → `\\\\` 就会把已生成的 `\\%` 变成 `\\\\%`（匹配反斜杠+任意内容）。
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def like_pattern(keyword: str) -> str:
    """构造 `%关键词%` 模式（已转义）。

    ## 调用方必须带 `escape="\\\\"`

    转义只是把 `%` 写成 `\\%`；SQL 里若不声明转义符，`\\%` 仍是「反斜杠 + 通配符」。
    SQLAlchemy 的 `.like(pattern, escape="\\\\")` 才会让数据库把 `\\%` 当成字面百分号。
    这一点很容易漏，所以本模块只产出 pattern、不封装 `.like`——漏了就写在调用处，
    评审查一眼就知道。
    """
    return f"%{escape_like(keyword.strip())}%"
