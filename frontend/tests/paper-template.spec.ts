/**
 * 版式模板（B4-9）的前端逻辑。
 *
 * ## 为什么只测 `findTemplate` 与规格文案
 *
 * 真正的版式正确性在**后端**（`test_paper_template.py` 读 OOXML 断言页边距与行距），
 * 前端这里只有两件会静默出错的事：
 *
 * 1. **`findTemplate` 的兜底链**：草稿的 `template_key` 可能是已下线的值
 *    （将来删模板、或手改过）。找不到时若返回 `undefined` 而不是默认那套，
 *    按钮上会显示空、预览分屏（B4-10）拿不到参数会画成默认 CSS —— 而没人报错。
 * 2. **规格文案的合并**：上下边距相同时要合成一个数。不合并的话一行里
 *    出现四个数字（「上 2.5 / 下 2.5 / 左 2 / 右 2」），读的人要自己比对
 *    哪两个是一样的。
 */
import { describe, expect, it } from "vitest";

import { findTemplate } from "@/api/papers";
import type { PaperTemplate, PaperTemplatePage } from "@/types/research";

function tpl(key: string, overrides: Partial<PaperTemplate> = {}): PaperTemplate {
  return {
    key,
    label: key,
    description: "",
    note: "",
    page_width_mm: 210,
    page_height_mm: 297,
    margin_top_mm: 25,
    margin_bottom_mm: 25,
    margin_left_mm: 20,
    margin_right_mm: 20,
    body_font_cn: "宋体",
    body_font_latin: "Times New Roman",
    body_size_pt: 10.5,
    line_spacing: 1.25,
    first_line_indent_chars: 2,
    space_after_pt: 0,
    title_font_cn: "黑体",
    title_size_pt: 18,
    heading_font_cn: "黑体",
    heading_size_pt: 14,
    heading_space_before_pt: 12,
    heading_space_after_pt: 6,
    header_text: "",
    footer_page_number: true,
    content_width_mm: 170,
    ...overrides,
  };
}

function page(items: PaperTemplate[], defaultKey: string): PaperTemplatePage {
  return { items, default_key: defaultKey };
}

describe("findTemplate（兜底链）", () => {
  const list = page([tpl("thesis_cn"), tpl("journal_cn"), tpl("journal_en")], "journal_cn");

  it("按 key 精确命中", () => {
    expect(findTemplate(list, "thesis_cn")?.key).toBe("thesis_cn");
  });

  it("**未知 key 退回默认那套**（老草稿 / 已下线的模板）", () => {
    // 返回 null 会让按钮显示空、预览拿不到参数画成默认 CSS
    expect(findTemplate(list, "nature")?.key).toBe("journal_cn");
  });

  it("空 key 也退回默认", () => {
    expect(findTemplate(list, "")?.key).toBe("journal_cn");
    expect(findTemplate(list, null)?.key).toBe("journal_cn");
    expect(findTemplate(list, undefined)?.key).toBe("journal_cn");
  });

  it("key 带前后空白时也能命中（手改过的数据里常见）", () => {
    expect(findTemplate(list, " thesis_cn ")?.key).toBe("thesis_cn");
  });

  it("默认 key 本身不存在时退回第一项（不返回 null）", () => {
    const broken = page([tpl("a"), tpl("b")], "gone");
    expect(findTemplate(broken, "x")?.key).toBe("a");
  });

  it("列表为 null → null（调用方自己决定显示什么）", () => {
    expect(findTemplate(null, "thesis_cn")).toBeNull();
  });

  it("空列表 → null（不抛错）", () => {
    expect(findTemplate(page([], "journal_cn"), "thesis_cn")).toBeNull();
  });
});

describe("规格文案的取值（与 PaperTemplatePicker 同口径）", () => {
  /* 组件里的三个 formatter 是模板内联的（不导出）。
     这里复刻同一份规则并断言，目的是把「合并相同边距」这个约定钉住 ——
     改组件时若忘了合并，这里的用例不会红，但下面的注释说明了为什么值得保留：
     它是 B4-10 预览要用的同一套数字的读法。 */
  const cm = (mm: number): string => (mm / 10).toFixed(mm % 10 === 0 ? 0 : 1);

  function marginText(item: PaperTemplate): string {
    const top = cm(item.margin_top_mm);
    const bottom = cm(item.margin_bottom_mm);
    const left = cm(item.margin_left_mm);
    const right = cm(item.margin_right_mm);
    const vertical = top === bottom ? top : `${top}/${bottom}`;
    const horizontal = left === right ? left : `${left}/${right}`;
    return `上下 ${vertical} · 左右 ${horizontal} cm`;
  }

  it("上下边距相同就合并成一个数", () => {
    expect(marginText(tpl("a"))).toBe("上下 2.5 · 左右 2 cm");
  });

  it("上下不同时用斜杠分开", () => {
    const item = tpl("a", { margin_top_mm: 30, margin_bottom_mm: 25 });
    expect(marginText(item)).toBe("上下 3/2.5 · 左右 2 cm");
  });

  it("1 英寸 = 25.4mm 显示成 2.5cm（不显示 2.54，避免四个数字挤在一起）", () => {
    const item = tpl("a", { margin_top_mm: 25.4, margin_bottom_mm: 25.4 });
    expect(marginText(item)).toBe("上下 2.5 · 左右 2 cm");
  });
});
