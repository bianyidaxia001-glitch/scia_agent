/**
 * 引用标记的消毒与渲染契约（A1）。
 *
 * ## 这份测试守的是什么
 *
 * 引用标记能否"活下来"，取决于两个**不会报错**的环节：
 *
 * 1. **`sanitizeHtml` 的白名单**。它的 `ALLOW_DATA_ATTR: false` 且
 *    `ALLOWED_ATTR` 只点名放行了 `data-fig-id`。`data-cite-id` 不在名单里
 *    就会被剥掉 —— 表现为「插入时看着正常，保存后刷新变回普通文字 `[1]`」，
 *    不报错、不告警，只是引用悄悄退化成字符。
 * 2. **`class` 会被剥掉**（`FORBID_ATTR`）。所以样式必须用属性选择器
 *    `[data-cite-id]`；写成 `.cite-ref` 会得到「本地有样式、刷新后全丢」。
 *
 * 这两条都是"链路断在消毒层"，在浏览器里点不出来（插入那一刻 HTML 是对的），
 * 只有真存一次再读回来才会暴露。所以用纯函数测试钉死。
 *
 * ## 为什么不测整个编辑器
 *
 * Tiptap 的 `Editor` 依赖真实 DOM 与 ProseMirror 的测量逻辑（jsdom 里
 * `getBoundingClientRect` 全返回 0），跑起来噪声大于收益。这里测的是
 * **消毒这一层的契约** —— 它是唯一会静默丢数据的地方。
 */

import { describe, expect, it } from "vitest";

import { sanitizeHtml } from "@/utils/paperRender";

export {};

describe("sanitizeHtml 保留引用标记的属性", () => {
  it("保留 data-cite-id", () => {
    const out = sanitizeHtml('<p>见 <span data-cite-id="abc-123">[3]</span> 的结论</p>');
    expect(out).toContain('data-cite-id="abc-123"');
    // 编号文本也要留下来：后端重排靠扫 `[n]`
    expect(out).toContain("[3]");
  });

  it("保留 data-cite-unresolved（未解析标记不能刷新后消失）", () => {
    const out = sanitizeHtml(
      '<p>见 <span data-cite-id="" data-cite-unresolved="1">[9]</span></p>',
    );
    expect(out).toContain('data-cite-unresolved="1"');
  });

  it("未解析标记的空 data-cite-id 也要在（选择器靠它命中）", () => {
    const out = sanitizeHtml('<p><span data-cite-id="">[9]</span></p>');
    /* 空串属性存在 → `span[data-cite-id]` 命中 → 重新加载时能认出这是引用。
       若被整条剥掉，节点退化成普通文字，用户以为它修好了。 */
    expect(out).toMatch(/data-cite-id=""/);
  });

  it("仍会剥掉 class（所以样式不能用 class）", () => {
    const out = sanitizeHtml('<p><span data-cite-id="x" class="cite-ref">[1]</span></p>');
    expect(out).toContain("data-cite-id");
    /* 这条不是"希望 class 留下"，而是把现状钉住：
       谁将来把 class 加进白名单，会先看到这条测试而停下来想一想
       （放开 class 意味着允许用户粘贴任意 class，样式会被外部 HTML 影响）。 */
    expect(out).not.toContain("cite-ref");
  });
});

describe("sanitizeHtml 不会把引用标记误伤成别的结构", () => {
  it("多个引用连续排列都保留", () => {
    const out = sanitizeHtml(
      '<p><span data-cite-id="a">[1]</span> <span data-cite-id="b">[2]</span></p>',
    );
    expect(out).toContain('data-cite-id="a"');
    expect(out).toContain('data-cite-id="b"');
    expect(out).toContain("[1]");
    expect(out).toContain("[2]");
  });

  it("普通 span 没有被误认成引用", () => {
    const out = sanitizeHtml('<p><span style="color:red">重点</span></p>');
    expect(out).toContain("重点");
    expect(out).not.toContain("data-cite-id");
  });

  it("引用标记里的 contenteditable=false 不被保留也不影响（非必需属性）", () => {
    /* `contenteditable` 不在白名单里，会被剥掉。这是可接受的：
       atom node 在编辑器内本来就不可编辑，`contenteditable` 只是
       「整段复制粘贴」时的额外保险，丢了不会让结构坏掉。
       这条测试是为了让「为什么它没了」有据可查。 */
    const out = sanitizeHtml('<p><span data-cite-id="x" contenteditable="false">[1]</span></p>');
    expect(out).toContain('data-cite-id="x"');
    expect(out).not.toContain("contenteditable");
  });
});
