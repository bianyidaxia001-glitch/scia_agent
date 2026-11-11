import { describe, expect, it } from "vitest";

import {
  MAX_REWRITE_CHARS,
  describeDelta,
  isMidWordSelection,
  readSelection,
  replaceAnchor,
  type RewriteAnchor,
} from "@/utils/rewrite";

/**
 * 选中段落改写（C03）—— 替换位置算术。
 *
 * 这里钉的核心问题：**采纳时必须用发起请求那一刻的选区**。用户点完「改写选中」
 * 后焦点离开 textarea，等结果的几秒里可能点别处、甚至切了章节。用「当前选区」
 * 替换会把结果写进错误位置，最坏情况是覆盖掉一段完全无关的正文。
 *
 * 所以 `replaceAnchor` 带防线：替换前先校验锚点位置的文字还是不是当初那段，
 * 不是就返回 stale，调用点据此拒绝采纳。
 */

const CONTENT =
  "激光增材制造在航空领域应用广泛。我们打了三组试样，孔隙率分别是 1.2%、2.8%、4.5%。" +
  "结果表明扫描速度过快会显著增加孔隙。后续需要进一步优化工艺窗口。";

/** 原文中「我们打了三组试样…」那一段的锚点。 */
function anchorOf(text: string, content = CONTENT): RewriteAnchor {
  const start = content.indexOf(text);
  expect(start, `测试数据里找不到这段：${text}`).toBeGreaterThanOrEqual(0);
  return { text, start, end: start + text.length };
}

const TARGET = "我们打了三组试样，孔隙率分别是 1.2%、2.8%、4.5%。";

describe("replaceAnchor", () => {
  it("正常替换：只动选中那段，前后文原样保留", () => {
    const anchor = anchorOf(TARGET);
    const out = replaceAnchor(CONTENT, anchor, "本研究制备了三组试样，孔隙率依次为 1.2%、2.8% 与 4.5%。");
    expect(out.stale).toBe(false);
    expect(out.content).toContain("激光增材制造在航空领域应用广泛。");
    expect(out.content).toContain("结果表明扫描速度过快会显著增加孔隙。");
    expect(out.content).toContain("本研究制备了三组试样");
    expect(out.content).not.toContain("我们打了三组试样");
  });

  it("光标落在替换后那段的末尾，方便接着改", () => {
    const anchor = anchorOf(TARGET);
    const replacement = "替换文本";
    const out = replaceAnchor(CONTENT, anchor, replacement);
    expect(out.caret).toBe(anchor.start + replacement.length);
    expect(out.content.slice(out.caret - replacement.length, out.caret)).toBe(replacement);
  });

  it("替换后总长度 = 原长 - 原文长 + 新文长", () => {
    const anchor = anchorOf(TARGET);
    const out = replaceAnchor(CONTENT, anchor, "短。");
    expect(out.content.length).toBe(CONTENT.length - TARGET.length + 2);
  });

  it("锚点处文字已变（用户中途编辑过）：拒绝替换，返回 stale 且内容不变", () => {
    const anchor = anchorOf(TARGET);
    // 模拟用户在等结果期间改了那一段
    const edited = CONTENT.replace(TARGET, "我们把试样数目改成了五组。");
    const out = replaceAnchor(edited, anchor, "改写结果");
    expect(out.stale).toBe(true);
    expect(out.content).toBe(edited);
  });

  it("锚点处文字被删掉一部分：同样拒绝", () => {
    const anchor = anchorOf(TARGET);
    const edited = CONTENT.replace(TARGET, "我们打了三组试样。");
    const out = replaceAnchor(edited, anchor, "改写结果");
    expect(out.stale).toBe(true);
  });

  it("end 超出当前长度（换了更短的章节）：拒绝，不静默追加到末尾", () => {
    const anchor = anchorOf(TARGET);
    const shorter = "只有一句话。";
    const out = replaceAnchor(shorter, anchor, "改写结果");
    expect(out.stale).toBe(true);
    expect(out.content).toBe(shorter);
  });

  it("start 为负：拒绝", () => {
    const out = replaceAnchor(CONTENT, { text: "x", start: -1, end: 5 }, "新");
    expect(out.stale).toBe(true);
  });

  it("start > end：拒绝", () => {
    const out = replaceAnchor(CONTENT, { text: "x", start: 10, end: 5 }, "新");
    expect(out.stale).toBe(true);
  });

  it("锚点为空段（start === end）允许，等价于在处插入", () => {
    const out = replaceAnchor("前后", { text: "", start: 1, end: 1 }, "中间");
    expect(out.stale).toBe(false);
    expect(out.content).toBe("前中间后");
  });

  it("替换整段：前后文都为空时不越界", () => {
    const out = replaceAnchor("整段", { text: "整段", start: 0, end: 2 }, "全新");
    expect(out.stale).toBe(false);
    expect(out.content).toBe("全新");
    expect(out.caret).toBe(2);
  });

  it("连续两次采纳同一锚点：第二次 stale（正文已变，锚点失效）", () => {
    const anchor = anchorOf(TARGET);
    const first = replaceAnchor(CONTENT, anchor, "第一次改写。");
    expect(first.stale).toBe(false);
    // 用同一个旧锚点再来一次 —— 必须被拦住，否则会错位替换
    const second = replaceAnchor(first.content, anchor, "第二次改写。");
    expect(second.stale).toBe(true);
    expect(second.content).toBe(first.content);
  });
});

describe("readSelection", () => {
  it("有效选区返回对应文本", () => {
    expect(readSelection(CONTENT, { start: 0, end: 5, valid: true })).toBe(
      CONTENT.slice(0, 5),
    );
  });

  it("valid=false 时返回空串（初始状态 {0,0,false} 不能被当成「选了点 0 之后」）", () => {
    expect(readSelection(CONTENT, { start: 0, end: 0, valid: false })).toBe("");
  });

  it("光标折叠（end === start）视为无选区", () => {
    expect(readSelection(CONTENT, { start: 10, end: 10, valid: true })).toBe("");
  });

  it("反向选区（end < start）视为无选区，不返回空串以外的东西", () => {
    expect(readSelection(CONTENT, { start: 20, end: 10, valid: true })).toBe("");
  });

  it("全选整章能取到全文", () => {
    expect(readSelection(CONTENT, { start: 0, end: CONTENT.length, valid: true })).toBe(CONTENT);
  });
});

describe("describeDelta", () => {
  it("变长显示 +N，方向 up", () => {
    expect(describeDelta(100, 130)).toEqual({ text: "+30", direction: "up" });
  });

  it("变短显示 -N，方向 down", () => {
    expect(describeDelta(100, 62)).toEqual({ text: "-38", direction: "down" });
  });

  it("零变化显示 0，方向 same", () => {
    expect(describeDelta(80, 80)).toEqual({ text: "0", direction: "same" });
  });
});

describe("MAX_REWRITE_CHARS", () => {
  it("与后端 PaperRewriteRequest.text 的 max_length 一致（4000）", () => {
    // 后端改上限时这里要同步，否则前端会放过一个必然 422 的请求
    expect(MAX_REWRITE_CHARS).toBe(4000);
  });
});

describe("isMidWordSelection", () => {
  const TEXT = "我们打了三组试样，孔隙挺多的，说明参数没调好。";

  it("切在词中间（两侧都是普通字）：提醒", () => {
    // 实测踩到的就是这一处：「孔隙|挺多|的」
    const start = TEXT.indexOf("挺多");
    const end = start + 2;
    expect(isMidWordSelection(TEXT, { start, end })).toBe(true);
  });

  it("从逗号后开始、到句号前结束：不提醒", () => {
    const start = TEXT.indexOf("说明");
    const end = TEXT.indexOf("。");
    expect(isMidWordSelection(TEXT, { start, end })).toBe(false);
  });

  it("贴着全文开头不算切在中间", () => {
    expect(isMidWordSelection(TEXT, { start: 0, end: 3 })).toBe(false);
  });

  it("贴着全文末尾不算切在中间", () => {
    expect(isMidWordSelection(TEXT, { start: TEXT.length - 3, end: TEXT.length })).toBe(false);
  });

  it("起点前面是标点：不提醒", () => {
    // 「我们打了三组试样，|孔隙挺多|的」—— 前面是逗号、后面是「的」
    const start = TEXT.indexOf("孔隙");
    const end = TEXT.indexOf("挺多") + 2;
    expect(TEXT[start - 1]).toBe("，");
    expect(isMidWordSelection(TEXT, { start, end })).toBe(false);
  });

  it("终点后面是标点：不提醒", () => {
    // 「我们打了三组试样|，孔隙挺多」—— 后面是逗号
    const start = 2;
    const end = TEXT.indexOf("，");
    expect(TEXT[end]).toBe("，");
    expect(isMidWordSelection(TEXT, { start, end })).toBe(false);
  });
});
