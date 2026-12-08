/**
 * 检索式构建器的纯逻辑（B3-20）。
 *
 * ## 为什么这份逻辑值得单测
 *
 * 界面上只是几个下拉框，但三处都会静默出错：
 * 1. 换字段不纠操作符 → 「标题 含」切成「年份」后仍是 `contains`，提交必 422；
 * 2. 空行不丢掉 → 后端 422，用户不知道是哪一行；
 * 3. 预览与实际不同源 → 用户照预览判断「为什么搜不到」，而发出去的是另一套。
 */

import { describe, expect, it } from "vitest";

import {
  blockGroups,
  buildConditions,
  buildGroups,
  blockReason,
  describeGroups,
  describeRows,
  newGroup,
  newRow,
  opsOf,
  rowsFromKeywords,
  rowReady,
  withField,
  type ExprRow,
} from "@/utils/searchExpression";

function row(over: Partial<ExprRow> = {}): ExprRow {
  return { ...newRow(), ...over };
}

describe("opsOf", () => {
  it("文本字段只给「含 / 等于」", () => {
    expect(opsOf("title").map((item) => item.value)).toEqual(["contains", "equals"]);
  });

  it("年份字段只给五个比较符", () => {
    expect(opsOf("year").map((item) => item.value)).toEqual(["eq", "gt", "gte", "lt", "lte"]);
  });

  it("两组不相交 —— 交集会让「年份含 2020」这种组合存在", () => {
    const text = new Set(opsOf("title").map((item) => item.value));
    const year = opsOf("year").map((item) => item.value);
    expect(year.some((op) => text.has(op))).toBe(false);
  });
});

describe("withField", () => {
  it("换成年份时把 contains 纠成 eq", () => {
    const next = withField(row({ field: "title", op: "contains", value: "2020" }), "year");
    expect(next.field).toBe("year");
    expect(next.op).toBe("eq");
  });

  it("换成文本字段时把 gt 纠成 contains", () => {
    const next = withField(row({ field: "year", op: "gt", value: "2020" }), "title");
    expect(next.op).toBe("contains");
  });

  it("合法组合原样保留（不要每次换字段都把用户选的符号重置）", () => {
    const next = withField(row({ field: "year", op: "gte", value: "2020" }), "year");
    expect(next.op).toBe("gte");
  });

  it("只改字段时不动值", () => {
    const next = withField(row({ field: "title", value: "选区熔化" }), "abstract");
    expect(next.value).toBe("选区熔化");
  });
});

describe("rowsFromKeywords", () => {
  it("每个关键词一行「标题 含」", () => {
    const rows = rowsFromKeywords(["激光", "熔池"]);
    expect(rows.map((item) => item.value)).toEqual(["激光", "熔池"]);
    expect(rows.every((item) => item.field === "title" && item.op === "contains")).toBe(true);
  });

  it("没有关键词时给一行空行（不要给空表格）", () => {
    const rows = rowsFromKeywords([]);
    expect(rows).toHaveLength(1);
    expect(rows[0].value).toBe("");
  });

  it("超过 4 个词只取前 4 个 —— 6 个条件基本搜不到东西", () => {
    expect(rowsFromKeywords(["a", "b", "c", "d", "e"])).toHaveLength(4);
  });

  it("空串与空白词被丢掉", () => {
    const rows = rowsFromKeywords(["  ", "激光"]);
    expect(rows.map((item) => item.value)).toEqual(["激光"]);
  });

  it("每行的 key 不同（删中间一行时输入框不会串内容）", () => {
    const rows = rowsFromKeywords(["a", "b"]);
    expect(rows[0].key).not.toBe(rows[1].key);
  });
});

describe("buildConditions", () => {
  it("丢掉空行 —— 用户可能留一行没用完就点检索", () => {
    const payload = buildConditions([row({ value: "激光" }), row({ field: "year", value: "  " })]);
    expect(payload).toHaveLength(1);
    expect(payload[0].value).toBe("激光");
  });

  it("年份转成数字", () => {
    const payload = buildConditions([row({ field: "year", op: "gt", value: "2020" })]);
    expect(payload[0].value).toBe(2020);
    expect(typeof payload[0].value).toBe("number");
  });

  it("文本不转数字（「2020」这个词要当字符串查）", () => {
    const payload = buildConditions([row({ field: "title", value: "2020" })]);
    expect(typeof payload[0].value).toBe("string");
  });

  it("词去首尾空格", () => {
    const payload = buildConditions([row({ value: "  选区熔化  " })]);
    expect(payload[0].value).toBe("选区熔化");
  });

  it("全空时返回空数组（调用方据此禁用按钮）", () => {
    expect(buildConditions([row(), row()])).toEqual([]);
  });
});

describe("describeRows", () => {
  it("计划表点名的例子", () => {
    const text = describeRows(
      [
        row({ field: "title", op: "contains", value: "选区熔化" }),
        row({ field: "year", op: "gt", value: "2020" }),
      ],
      "AND",
    );
    expect(text).toBe('标题 含 "选区熔化" AND 年份 > 2020');
  });

  it("OR 连接词要跟着变", () => {
    const text = describeRows(
      [row({ field: "author", op: "contains", value: "张三" }), row({ field: "venue", op: "equals", value: "Nature" })],
      "OR",
    );
    expect(text).toContain(" OR ");
    expect(text).toContain("作者 含");
  });

  it("空行不进预览（否则预览里有空洞，看不出实际会发几条）", () => {
    const text = describeRows([row({ value: "激光" }), row()], "AND");
    expect(text).toBe('标题 含 "激光"');
  });

  it("年份后面不加引号", () => {
    const text = describeRows([row({ field: "year", op: "gte", value: "2018" })], "AND");
    expect(text).toBe("年份 ≥ 2018");
  });
});

describe("blockReason", () => {
  it("全空时给出可执行的理由", () => {
    expect(blockReason([row()])).toBe("至少填一条条件");
  });

  it("有值就允许检索", () => {
    expect(blockReason([row({ value: "激光" })])).toBe("");
  });

  it("年份不是四位数字时要拦住并说明", () => {
    const reason = blockReason([row({ field: "year", op: "gt", value: "20" })]);
    expect(reason).toContain("四位数字");
    expect(reason).toContain("20");
  });

  it("年份超上限也拦（后端会 422，前端先说清）", () => {
    const future = String(new Date().getFullYear() + 5);
    expect(blockReason([row({ field: "year", op: "gt", value: future })])).not.toBe("");
  });

  it("文本行是数字也无所谓（不受年份校验影响）", () => {
    expect(blockReason([row({ field: "title", value: "20" })])).toBe("");
  });
});

describe("rowReady", () => {
  it("只有空白视为未填", () => {
    expect(rowReady(row({ value: "   " }))).toBe(false);
    expect(rowReady(row({ value: "x" }))).toBe(true);
  });
});

/* ---------------------------------------------------------------------------
 * 条件组（B7-6）
 * ---------------------------------------------------------------------------
 *
 * 守的是「两层不能被压成一层」。`(A AND B) OR C` 与 `A AND B OR C`
 * 在数据库里是两种结果，而在界面上只差一对括号。
 */

describe("条件组（B7-6）", () => {
  it("buildGroups 按组组装，组内空行丢掉", () => {
    const g1 = newGroup([{ ...newRow(), value: "选区熔化" }, { ...newRow(), value: "" }]);
    const g2 = newGroup([{ ...newRow("abstract"), value: "孔隙" }]);

    // 直接用对象构造，避免依赖 newGroup 内部的 key 顺序
    const payload = buildGroups([
      { ...g1, joiner: "AND" },
      { ...g2, joiner: "OR" },
    ]);

    expect(payload).toHaveLength(2);
    expect(payload[0].conditions).toHaveLength(1); // 空行被丢
    expect(payload[1].conditions).toHaveLength(1);
    expect(payload[1].joiner).toBe("OR");
  });

  it("整组为空时该组被丢弃（不是报错）", () => {
    const filled = newGroup([{ ...newRow(), value: "选区熔化" }]);
    const empty = newGroup([newRow()]);

    const payload = buildGroups([filled, empty]);
    expect(payload).toHaveLength(1);
  });

  it("全部为空时返回空数组，调用方据此禁用按钮", () => {
    expect(buildGroups([newGroup([newRow()])])).toEqual([]);
  });

  it("describeGroups 给每组加括号", () => {
    const a = newGroup([{ ...newRow(), value: "选区熔化" }, { ...newRow("year", "gt"), value: "2020" }]);
    const b = newGroup([{ ...newRow("abstract"), value: "孔隙" }]);

    const text = describeGroups([a, b], "OR");
    // 不加括号的话「A AND B OR C」读不出分组
    expect(text).toContain("(");
    expect(text).toContain(") OR (");
    expect(text).toContain('标题 含 "选区熔化"');
    expect(text).toContain("年份 > 2020");
  });

  it("blockGroups：至少填一组", () => {
    expect(blockGroups([newGroup([newRow()])], "OR")).toContain("至少");
  });

  it("blockGroups：报出是哪一组的年份填错", () => {
    const good = newGroup([{ ...newRow(), value: "选区熔化" }]);
    const bad = newGroup([{ ...newRow("year", "gt"), value: "20" }]);

    const reason = blockGroups([good, bad], "OR");
    expect(reason).toContain("第 2 组");
    expect(reason).toContain("年份");
  });

  it("blockGroups：组间连接必须是 AND/OR", () => {
    const ok = newGroup([{ ...newRow(), value: "选区熔化" }]);
    // 故意传非法值（后端也会拒，但前端不该把非法值发出去）
    expect(blockGroups([ok], "XOR" as "AND")).not.toBe("");
  });

  it("单层与两层的预览格式一致（同一个 describeRows 打底）", () => {
    const rows = [{ ...newRow(), value: "选区熔化" }];
    // 单层：不带括号
    expect(describeRows(rows, "AND")).not.toContain("(");
    // 两层：一组也带括号 —— 否则与单层看起来一样，用户分不清现在是哪种模式
    expect(describeGroups([newGroup(rows)], "AND")).toContain("(");
  });
});
