"""从 OpenAPI schema 生成最小合法请求体。

## 为什么需要

写路径巡检（`_smoke_write_path.py`）原先一律发空 `{}`。对 PATCH 有效（本项目
「只改传上来的字段」），但对 POST 会直接 422 —— **权限判断根本没被走到**。

21 条端点因此停在「未判定」。这个数字很难看，但它诚实地反映了一件事：
**空 body 测不了这些端点的权限**。

## 设计取舍：只求「能过校验」，不求「业务上合理」

目标不是造一个真实请求，而是造一个能穿过 pydantic 校验、到达权限判断的请求。
所以：

| JSON 类型 | 填什么 | 理由 |
|---|---|---|
| `object` | 只填 **required** 字段 | 可选字段不填不影响校验 |
| `string` | `""`，有 `enum`/`minLength` 时照办 | 空串能过多数校验，过不了的按约束补 |
| `integer` / `number` | `0`，有 `minimum` 时取它 | — |
| `boolean` | `false` | — |
| `array` | `[]`，有 `minItems` 时填 N 个占位 | — |
| `$ref` | 递归解析（带深度上限，防环） | — |
| `oneOf`/`anyOf` | 取第一个分支 | 猜错就是 422，会如实记成未判定 |
| `format: uuid` | **不填假 uuid**，返回 None 让调用方跳过 | 假 uuid 会得到「不存在」而不是「无权」，分不清 |

最后一条是刻意的：**`uuid` 字段必须由调用方用真样本填**，否则测出来的 404
无法区分「权限拒绝」与「资源不存在」——这正是整个项目反复踩的那个坑。

## 不支持

- `multipart/form-data`（文件上传）：需要真造文件，且 8 条端点里有 6 条还要
  额外的业务前置条件。明确返回 `None` + 原因，让巡检如实记"未判定"。
- 需要跨字段一致性的（如 `condition_groups` 与 `conditions` 互斥）：
  生成器只看单字段约束，管不了这个。
"""

from __future__ import annotations

from typing import Any

#: 递归上限。防 `$ref` 成环（本项目的 schema 里有自引用）。
MAX_DEPTH = 8


class Undecidable(Exception):
    """这个 body 造不出来，且原因值得写进报告。"""


def minimal_body(spec: dict, operation: dict) -> tuple[dict | None, str]:
    """返回 `(body, 说明)`。`body=None` 时说明非空，写进报告。"""
    rb = operation.get("requestBody")
    if not rb:
        return None, "无 requestBody"

    content = rb.get("content") or {}
    picked = None
    for ctype, media in content.items():
        if ctype.split(";")[0].strip() == "application/json":
            picked = media
            break
    if picked is None:
        kinds = ", ".join(sorted(content.keys())) or "（空）"
        return None, f"只有非 JSON 内容类型：{kinds}"

    try:
        body = _fill(spec, picked.get("schema") or {}, depth=0)
    except Undecidable as exc:
        return None, str(exc)

    if not isinstance(body, dict):
        return None, f"生成的 body 不是对象：{type(body).__name__}"
    return body, ""


def _resolve(spec: dict, schema: dict) -> dict:
    """解开 `$ref`（只支持本文件内的 `#/components/schemas/...`）。"""
    seen = 0
    while "$ref" in schema and seen < MAX_DEPTH:
        ref = str(schema["$ref"])
        if not ref.startswith("#/components/schemas/"):
            raise Undecidable(f"不支持的 $ref：{ref}")
        name = ref.rsplit("/", 1)[-1]
        schema = (spec.get("components", {}).get("schemas", {}) or {}).get(name) or {}
        seen += 1
    if "$ref" in schema:
        raise Undecidable("$ref 解析层数过深（疑似成环）")
    return schema


def _fill(spec: dict, schema: dict, *, depth: int) -> Any:
    if depth > MAX_DEPTH:
        raise Undecidable("schema 嵌套过深")
    schema = _resolve(spec, schema)

    # 联合类型：取第一个分支。猜错会被 422 挡住，如实记未判定
    for key in ("oneOf", "anyOf"):
        if key in schema and schema[key]:
            return _fill(spec, schema[key][0], depth=depth + 1)

    if "enum" in schema and schema["enum"]:
        return schema["enum"][0]

    if "const" in schema:
        return schema["const"]

    if schema.get("type") is None and "properties" in schema:
        schema = {**schema, "type": "object"}

    kind = schema.get("type")

    if kind == "object":
        out: dict[str, Any] = {}
        required = schema.get("required") or []
        props = schema.get("properties") or {}
        for name in required:
            sub = props.get(name)
            if sub is None:
                raise Undecidable(f"required 字段 {name} 没有 schema")
            out[name] = _fill(spec, sub, depth=depth + 1)
        return out

    if kind == "array":
        items = schema.get("items") or {}
        min_items = int(schema.get("minItems") or 0)
        if min_items == 0:
            return []
        return [_fill(spec, items, depth=depth + 1) for _ in range(min(2, min_items))]

    if kind == "string":
        if schema.get("format") == "uuid":
            # **不能用假 uuid**：会得到"不存在"而不是"无权"，两种 404 分不清
            raise Undecidable("需要真实 uuid（假 uuid 会混淆权限拒绝与资源不存在）")
        if schema.get("format") in ("binary", "base64"):
            raise Undecidable(f"需要二进制内容（format={schema.get('format')}）")
        low = int(schema.get("minLength") or 0)
        if low == 0:
            return ""
        # 有下限时用最小长度的占位串；pattern 猜不动，交给校验去拒
        return "x" * max(low, 1)

    if kind == "integer":
        low = schema.get("minimum")
        return int(low) if low is not None else 0

    if kind == "number":
        low = schema.get("minimum")
        return float(low) if low is not None else 0.0

    if kind == "boolean":
        return False

    if kind == "null":
        return None

    raise Undecidable(f"不认识的类型：{kind!r}")
