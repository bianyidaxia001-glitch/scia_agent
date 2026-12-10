/**
 * 引用标记节点（A1）。
 *
 * ## 它解决什么
 *
 * 原先正文里存的是 `[1]` 两个字符（`PaperView` 的 `handle.insertText`）。
 * 后果是「引用池」和「正文」之间只剩**位置**这一条联系：
 *
 * - 删掉正文的 `[1]`，池不知道少了一条，编号要靠扫文本重算；
 * - 点 `[1]` 没有任何反应（它只是文字）；
 * - 无法回答「这句引的是哪篇」。
 *
 * 现在每处引用带 `data-cite-id="<document uuid>"`，于是：
 * 引用知道自己是哪篇文献 → 可点击、可核对、可检测「池里已删但正文还引着」。
 *
 * ## 为什么是 `Node` 而不是 `Mark`
 *
 * Mark 修饰一段**已有文本**（像加粗），文本内容本身是自由的 —— 用户可以
 * 把光标放进 `[1]` 中间打字，变成 `[1x]`，结构就散了。
 *
 * 这里要的是「一个不可拆的整体标记」，所以做成 `atom: true` 的 inline node：
 * 光标进不去、不会被打字改坏、一次点击选中整个（正是「点引用弹卡片」要的）。
 * Tiptap 的 `Mention` 也是这个模式。
 *
 * ## 编号为什么不存进属性
 *
 * 编号 = **引用池里的位置**，而池顺序会因为「重排编号」而变。
 *
 * 如果编号存在 `data-cite-n` 里，后端重排就必须同时改属性和文本两处 ——
 * 而重排逻辑（`backend/app/services/paper.py::renumber_citations`）是
 * 一条 `CITATION_MARK_RE = \[(\d+)\]` 的正则替换，它只认文本。
 *
 * 所以这里的取舍是：**编号只以文本形态存在，`data-cite-id` 是唯一的结构化信息**。
 *
 *   ```html
 *   <span data-cite-id="0f3a…">[3]</span>
 *   ```
 *
 * 好处很实在：
 * - 后端重排**一行都不用改** —— 它把 `[3]` 换成 `[1]` 时，`data-cite-id` 原样保留；
 * - 重新加载后 `parseHTML` 从文本里读出 `index=1`，与后端结果天然一致；
 * - 旧数据（纯文本 `[n]`）与新数据可以**混存**，不需要一次性迁移。
 *
 * 代价是 `index` 要每次从 DOM 文本解析（见 `parseHTML`）。这很便宜，且
 * 它保证了「显示的编号」与「后端认的编号」不可能不一致 —— 因为它们
 * 本来就是同一份数据。
 *
 * ## `data-cite-unresolved`
 *
 * 正文引了、但引用池里找不到对应文献时置 `1`。渲染成灰底 + 虚下划线，
 * 点击弹「这条引用的文献不在库里」。
 *
 * **绝不猜 docId**：宁可显示「未解析」，也不能把一句话引到错误的文献上。
 * 这是全项目唯一「错得比缺更严重」的地方 —— 参考文献标错了，读者会去查错的论文。
 */

import { Node, mergeAttributes } from "@tiptap/core";

export interface CitationRefAttrs {
  /** 目标文献 id（`documents.id`）。为 null 表示未解析。 */
  docId: string | null;
  /** 正文中显示的编号（与引用池位置一致）。 */
  index: number;
  /** 是否未解析（池里找不到）。 */
  unresolved: boolean;
}

/** 只匹配本扩展自己渲染出来的 span（属性顺序固定，见 `renderHTML`）。 */
export const OWN_SPAN_RE = /data-cite-id="([^"]*)"/;

declare module "@tiptap/core" {
  interface Commands<ReturnType> {
    citationRef: {
      /**
       * 插入一处引用。
       *
       * 用法：`editor.chain().focus().insertCitationRef({ docId, index }).run()`
       */
      insertCitationRef: (attrs: CitationRefAttrs) => ReturnType;
    };
  }
}

export const CitationRef = Node.create({
  name: "citationRef",
  group: "inline",
  inline: true,
  atom: true,
  /**
   * 选中后可以整块删掉（Backspace 一次删一个引用，而不是删一个字符）。
   * atom node 默认就是这样，这里显式写出来是为了让读代码的人不必去查文档。
   */
  selectable: true,
  draggable: false,

  addAttributes() {
    return {
      docId: {
        default: null,
        parseHTML: (element: HTMLElement) => {
          const value = element.getAttribute("data-cite-id");
          return value === null || value === "" ? null : value;
        },
        /**
         * **未解析时输出空串，不是省略属性。**
         *
         * 两个都在害处，但空串的害处小得多：
         *
         * - 输出 `data-cite-id="null"` → `"null"` 是**真值字符串**，
         *   下游 `if (docId)` 判得过去，于是「未解析」的引用会被当成
         *   指向一篇 id 叫 "null" 的文献（这是最坏的结果）。
         * - 省略属性 → `span[data-cite-id]` 选择器匹配不到，这个节点
         *   在**重新加载时退化成普通文字**。用户以为它修好了，其实结构丢了。
         * - 输出 `data-cite-id=""` → 选择器匹配得到（属性存在），
         *   `parseHTML` 读到空串返回 `null`，`unresolved` 仍为 true。正确。
         */
        renderHTML: (attributes: Record<string, unknown>) => {
          const value = attributes.docId;
          return value === null || value === undefined || value === ""
            ? { "data-cite-id": "" }
            : { "data-cite-id": String(value) };
        },
      },
      index: {
        default: 0,
        /**
         * 从文本里解析。文本形如 `[3]`。
         *
         * 解析失败（用户手改过 HTML、文本被吃掉）时返回 0，渲染成 `[?]` ——
         * 明确的坏值比静默显示成 `[1]` 好：`[1]` 看着正常，会让人以为引用没错。
         */
        parseHTML: (element: HTMLElement) => {
          const match = /\[(\d+)\]/.exec(element.textContent ?? "");
          return match ? Number(match[1]) : 0;
        },
        /** 编号不写进属性（见文件头「编号为什么不存进属性」）。 */
        renderHTML: () => ({}),
      },
      unresolved: {
        default: false,
        parseHTML: (element: HTMLElement) =>
          element.getAttribute("data-cite-unresolved") === "1",
        renderHTML: (attributes: Record<string, unknown>) =>
          attributes.unresolved === true ? { "data-cite-unresolved": "1" } : {},
      },
    };
  },

  parseHTML() {
    return [
      {
        /* 只认自己渲染出来的 span。
           未解析的引用输出 `data-cite-id=""`（空串），同样命中这个选择器 ——
           这是有意的，见 `docId.renderHTML` 的注释。用户粘贴进来的
           带样式的 `<span style=...>` 没有这个属性，不会被误认成引用。 */
        tag: "span[data-cite-id]",
        priority: 60,
      },
    ];
  },

  renderHTML({ node, HTMLAttributes }) {
    const index = Number(node.attrs.index) || 0;
    const text = index > 0 ? `[${index}]` : "[?]";
    return [
      "span",
      mergeAttributes(HTMLAttributes, {
        /* **不加 class**：`sanitizeHtml` 的 `FORBID_ATTR` 里有 `class`
           （见 `utils/paperRender.ts`），存进去就会被剥掉 —— 那时
           「写好了样式但页面没反应」，而且没有任何报错。
           样式一律用属性选择器 `[data-cite-id]` 命中。 */
        /* `contenteditable=false`：atom node 已不可编辑，但「整段复制粘贴」时
           浏览器仍可能把光标放进去，加这个属性彻底断掉。 */
        contenteditable: "false",
      }),
      text,
    ];
  },

  addCommands() {
    return {
      insertCitationRef:
        (attrs) =>
        ({ chain }) =>
          chain()
            .insertContent({
              type: this.name,
              attrs: {
                docId: attrs.docId ?? null,
                index: attrs.index,
                unresolved: attrs.unresolved ?? false,
              },
            })
            /* 引用后面补一个空格：连着写 `[1][2]` 时两块的边界分不清，
               而学术写作里 `[1, 2]` 与 `[1][2]` 都常见，交给用户决定要不要合并。 */
            .insertContent(" ")
            .run(),
    };
  },
});

export default CitationRef;
