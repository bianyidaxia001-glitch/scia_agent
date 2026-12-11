/**
 * 交叉引用标记（A5）：正文里的「图 3」「表 2」「式 (5)」。
 *
 * ## 为什么不把 `CitationRef` 泛化成 `RefMark`
 *
 * 方案表原来写的是「把 `CitationMark` 泛化为 `RefMark`」。落地时改成**新建一个节点**，
 * 三条理由都是硬的：
 *
 * 1. **编号的来源不同。** 引用的号 = 引用池里的位置，由后端
 *    `renumber_citations` 扫 `[n]` 文本重排；图/表/公式的号 = 它在文中的出现次序，
 *    由前端 `figureCaption.ts` / `paperMath.ts` 算。混进一个节点后，
 *    「这次重排该动哪些、由谁动」要在这个节点里分叉判断。
 * 2. **`parseHTML` 的选择器会互相抢。** 两者都是 `<span data-…>`，
 *    一个写错就整体串味：引用被当成交叉引用（`[3]` 显示成「图 ?」），
 *    或者反过来 —— 而这**不报错**，只是页面上的数字变了。
 * 3. **风险面。** A1/A2/A4 已交付并各有测试守着 `CitationRef` 的形态
 *    （`data-cite-id` 是唯一结构化信息、编号不存属性）。动它等于动一条
 *    已验收的链路，收益只有「少一个文件」。
 *
 * 所以共用的是**思路**（atom node + 编号只以文本形态存在 + `data-*` 存 id），
 * 不是同一个类。
 *
 * ## 编号为什么仍然不存属性
 *
 * 与 `CitationRef` 同一条取舍：文本是给人看的，`data-xref-id` 是给程序看的。
 * 存两份必然有一天不一致，而**不一致的那一份才是用户看到的**。
 *
 * 但交叉引用比引用多一步：改号时要知道「这个 targetId 现在是第几号」。
 * 那个映射由重排函数现算（见 `utils/xref.ts` 的 `buildXrefNumbers`），
 * 不从节点属性读 —— 否则又多一份可能过期的数据。
 *
 * ## 三种 kind 的定位符不一样（这是实现的真实约束）
 *
 * | kind | 定位符 | 从哪来 |
 * |---|---|---|
 * | `fig` | 图库 id | `<img data-fig-id>`，插图时就有 |
 * | `tab` | 表格 id | `<table data-tab-id>`，插入表格时生成 |
 * | `eq` | 公式 label | `$$…$$ {#label}` 里的 label |
 *
 * 所以「能不能被交叉引用」= 「有没有稳定 id」。走图库以外的图片（用户直接
 * 粘贴进来的 base64）**没有 fig-id，不能被引用** —— 这是有意不猜：
 * 靠 `src` 的哈希当 id 的话，同一张图重新上传一次就断链。
 */

import { Node, mergeAttributes } from "@tiptap/core";

/** 引用目标的三类。 */
export type XrefKind = "fig" | "tab" | "eq";

/** 每种 kind 的中文前缀。渲染与解析共用，避免两处写法漂移。 */
export const XREF_LABELS: Record<XrefKind, string> = {
  fig: "图",
  tab: "表",
  eq: "式",
};

/**
 * 带编号的显示文本。
 *
 * - 图 / 表：`图 3`、`表 2`（空格分隔，与图注 `图 1 · 标题` 同一手感）
 * - 式：`式 (5)`（公式自己的编号带括号，引用时保留，读者才认得出是同一个号）
 */
export function xrefText(kind: XrefKind, number: number): string {
  if (number <= 0) return `${XREF_LABELS[kind]} ${kind === "eq" ? "(?)" : "?"}`;
  return kind === "eq" ? `${XREF_LABELS.eq} (${number})` : `${XREF_LABELS[kind]} ${number}`;
}

/** 从一段显示文本里读出编号。读不出返回 0（渲染成 `?`）。 */
export function parseXrefNumber(kind: XrefKind, text: string): number {
  const source = String(text ?? "");
  const match =
    kind === "eq" ? /\(\s*(\d+)\s*\)/.exec(source) : /(\d+)/.exec(source);
  if (match === null) return 0;
  const value = Number(match[1]);
  return Number.isFinite(value) && value > 0 ? value : 0;
}

export interface XrefAttrs {
  kind: XrefKind;
  /** 目标 id。`fig` = 图库 uuid；`tab` = 表格 uuid；`eq` = 公式 label */
  targetId: string | null;
  /** 正文里显示的编号。0 = 未解析 */
  number: number;
  /** 目标在文中找不到 */
  unresolved: boolean;
}

declare module "@tiptap/core" {
  interface Commands<ReturnType> {
    xrefMark: {
      /** 插入一处交叉引用。 */
      insertXref: (attrs: Omit<XrefAttrs, "number" | "unresolved"> & {
        number?: number;
      }) => ReturnType;
    };
  }
}

export const XrefMark = Node.create({
  name: "xrefMark",
  group: "inline",
  inline: true,
  atom: true,
  selectable: true,
  draggable: false,

  addAttributes() {
    return {
      kind: {
        default: "fig" as XrefKind,
        parseHTML: (element: HTMLElement) => {
          const value = element.getAttribute("data-xref-kind") ?? "";
          // 只认三种；读到别的值退回 fig 而不是抛错 ——
          // 老内容 / 手改过的 HTML 不该让整章打不开
          return value === "tab" || value === "eq" ? value : "fig";
        },
        renderHTML: (attributes: Record<string, unknown>) => ({
          "data-xref-kind": String(attributes.kind ?? "fig"),
        }),
      },
      targetId: {
        default: null,
        parseHTML: (element: HTMLElement) => {
          const value = element.getAttribute("data-xref-id");
          return value === null || value === "" ? null : value;
        },
        /**
         * 与 `CitationRef` 同一取舍：未解析时输出**空串**而不是省略属性。
         *
         * - 输出 `data-xref-id="null"` → `"null"` 是真值字符串，下游会去找
         *   一个 id 叫 "null" 的图，永远找不到但判得过去；
         * - 省略属性 → `span[data-xref-id]` 匹配不到，重新加载时**退化成普通文字**，
         *   用户以为它没事了，其实结构已经丢了。
         */
        renderHTML: (attributes: Record<string, unknown>) => {
          const value = attributes.targetId;
          return value === null || value === undefined || value === ""
            ? { "data-xref-id": "" }
            : { "data-xref-id": String(value) };
        },
      },
      number: {
        default: 0,
        /** 从显示文本解析（见文件头「编号为什么仍然不存属性」）。 */
        parseHTML: (element: HTMLElement) => {
          const kind = (element.getAttribute("data-xref-kind") ?? "fig") as XrefKind;
          return parseXrefNumber(kind === "tab" || kind === "eq" ? kind : "fig", element.textContent ?? "");
        },
        renderHTML: () => ({}),
      },
      unresolved: {
        default: false,
        parseHTML: (element: HTMLElement) =>
          element.getAttribute("data-xref-unresolved") === "1",
        renderHTML: (attributes: Record<string, unknown>) =>
          attributes.unresolved === true ? { "data-xref-unresolved": "1" } : {},
      },
    };
  },

  parseHTML() {
    return [
      {
        /* 只认自己渲染出来的 span。`data-xref-id=""`（未解析）同样命中 ——
           这是有意的，见 `targetId.renderHTML` 的注释。 */
        tag: "span[data-xref-id]",
        priority: 60,
      },
    ];
  },

  renderHTML({ node, HTMLAttributes }) {
    const kind = (node.attrs.kind ?? "fig") as XrefKind;
    const number = Number(node.attrs.number) || 0;
    const unresolved = node.attrs.unresolved === true || number <= 0;
    return [
      "span",
      mergeAttributes(HTMLAttributes, {
        /* **不加 class**：`sanitizeHtml` 的 `FORBID_ATTR` 里有 `class`，
           存进去就被剥掉，样式静默失效。样式一律用属性选择器
           `[data-xref-kind]` 命中（见 PaperView 的样式段）。 */
        contenteditable: "false",
      }),
      xrefText(kind, unresolved ? 0 : number),
    ];
  },

  addCommands() {
    return {
      insertXref:
        (attrs) =>
        ({ chain }) =>
          chain()
            .insertContent({
              type: this.name,
              attrs: {
                kind: attrs.kind,
                targetId: attrs.targetId ?? null,
                number: attrs.number ?? 0,
                unresolved: (attrs.number ?? 0) <= 0,
              },
            })
            .run(),
    };
  },
});

export default XrefMark;
