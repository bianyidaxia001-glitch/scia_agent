<script setup lang="ts">
/**
 * 富文本编辑器（B4-11）。Tiptap 3 + StarterKit 的薄封装。
 *
 * ## 为什么要封装而不是在页面里直接用 `useEditor`
 *
 * 页面里直接写 Tiptap 会带出四类必须一致处理的东西：
 *
 * 1. **`v-model` 的回环**：外部改 `modelValue`（切章、回滚、生成结果）时要
 *    `setContent`，但用户打字触发的 `update` 又不能再 `setContent` 回来 ——
 *    回环一次光标就跳到开头。整项目只有这里判一次「内容是不是真的不同」。
 * 2. **空文档归一**：Tiptap 的空文档是 `<p></p>`，不归一的话空章节会被当成
 *    「非空」，导出 Word 多出一堆空标题。
 * 3. **只读态**：参考文献章要展示但不能编辑。`editable` 切换在 Tiptap 里
 *    是实例级设置，忘了切就会出现「只读章还能打字」。
 * 4. **对外只暴露语义方法**（`focusEnd` / `insertText` / `getSelectionPlain`），
 *    不把 `editor` 实例漏出去 —— 漏出去之后每个调用点都会自己拼
 *    `editor.chain().focus()...`，Tiptap 大版本升级时满地改。
 *
 * ## 为什么不用 `@tiptap/extension-placeholder`
 *
 * 占位符只是「空的时候显示一行灰字」。引一个扩展要它自己的 CSS 与
 * `is-editor-empty` 类名约定，而 `editor.isEmpty` 已经能给出同样的判断。
 * 少一个依赖，升级时少一处要跟。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { Editor, EditorContent } from "@tiptap/vue-3";
import type { Editor as CoreEditor } from "@tiptap/core";
import { Extension } from "@tiptap/core";
import type { Transaction } from "@tiptap/pm/state";
import { NodeSelection, Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";
import type { Node as PMNode } from "@tiptap/pm/model";
import StarterKit from "@tiptap/starter-kit";
import { TableKit } from "@tiptap/extension-table";
import { Table } from "@tiptap/extension-table";
import Image from "@tiptap/extension-image";
import { fromEditorHtml, htmlToPlain, toEditorHtml } from "@/utils/richText";
import { newEqLabel, normalizeLatexInput } from "@/utils/paperMath";
import { escapeHtml } from "@/utils/paperRender";
import { CitationRef } from "@/extensions/CitationRef";
import { XrefMark } from "@/extensions/XrefMark";
import type { BlockKind, EditorFormatState } from "@/utils/editorFormat";
import {
  findMatchesInSegments,
  normalizeFindQuery,
  type FindMatch,
  type FindSegment,
} from "@/utils/editorFind";

const props = withDefaults(
  defineProps<{
    /** 存储值（HTML 或纯文本，两种都能吃） */
    modelValue: string;
    editable?: boolean;
    placeholder?: string;
    /** 编辑区最小高度，px */
    minHeight?: number;
    ariaLabel?: string;
    /**
     * 是否藏掉组件自带的格式工具条（W2-1，2026-12-19）。
     *
     * 论文页改 Word 式之后，格式条（H1/H2/H3 · B/I/U · 插入引用 …）搬到
     * `PaperView` 顶部的 `.paper-formatbar`（固定不随内容滚动）；
     * 编辑器里再留一份就是同一排按钮出现两次。这边传 `true`，
     * 状态通过 `format-state` 事件同步、动作通过 expose 的方法调用。
     */
    hideToolbar?: boolean;
    /**
     * 正文查找词（W2-2，2026-12-20）：非空时文档里全部命中都用 ProseMirror
     * decoration 高亮（不写进 HTML —— decoration 只在视图层，保存的内容不会被污染）。
     */
    findQuery?: string;
    /** 当前第几条命中（1 起；0 = 没有当前）。当前那条用更深的底色 + 描边。 */
    findCurrent?: number;
  }>(),
  {
    editable: true,
    placeholder: "",
    minHeight: 480,
    ariaLabel: "正文编辑器",
    hideToolbar: false,
    findQuery: "",
    findCurrent: 0,
  },
);

/**
 * Image 扩展 + `data-fig-id`。
 *
 * ## 为什么要 extend 而不是在 `configure` 里传 `HTMLAttributes`
 *
 * `HTMLAttributes` 是「渲染时固定加上的属性」，它接受不了**每个节点不同**的值
 * （每张图的图库 id 都不一样）。要按实例存，必须在 `addAttributes` 里声明
 * 解析与渲染规则。
 *
 * `parseHTML` / `renderHTML` 都写成「读到就用、读不到就不输出」：
 * 老内容里没有这个属性，不能因此报错或渲染出 `data-fig-id="null"`。
 */
const FigureImage = Image.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      "data-fig-id": {
        default: null,
        parseHTML: (element: HTMLElement) => element.getAttribute("data-fig-id"),
        renderHTML: (attributes: Record<string, unknown>) => {
          const value = attributes["data-fig-id"];
          return value === null || value === undefined || value === ""
            ? {}
            : { "data-fig-id": String(value) };
        },
      },
    };
  },
});

/**
 * Table 扩展 + `data-tab-id`（A5）。
 *
 * ## 为什么表格需要自己的 id
 *
 * 交叉引用「表 2」必须靠一个**稳定标识**找到目标。表格本身没有 id
 * （DOM 里 `<table>` 也没有天然主键），所以插入时生成一个。
 *
 * 三条不能用的替代方案：
 *
 * - **用出现次序当 id**（`第 3 个表`）：在中间插一张表，后面所有引用全部指错，
 *   而且**不报错**。
 * - **用内容哈希**：用户改一个单元格就断链，还是静默的。
 * - **用行列表头的文字**（`表[指标][数值]`）：改表头同样断链，且中文表头会撞。
 *
 * 随机串是唯一「插入即固定、内容怎么改都不变」的选择。
 *
 * ## 为什么是 `Table` 而不是 `TableKit`
 *
 * `TableKit` 是「Table + TableRow + TableCell + TableHeader」的打包。
 * 要在 Table 上加属性，必须单独 extend 它 —— 而 `TableKit` 接受
 * `table` 配置项（见下方 `TableKit.configure`），所以这里 extend 出来的
 * `TableWithId` 通过那个配置项替换掉 kit 里的 Table，其余三个节点仍由 kit 提供。
 * 这样既拿到 id，又不用把四个节点全部手写一遍。
 */
const TableWithId = Table.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      "data-tab-id": {
        default: null,
        parseHTML: (element: HTMLElement) => element.getAttribute("data-tab-id"),
        renderHTML: (attributes: Record<string, unknown>) => {
          const value = attributes["data-tab-id"];
          return value === null || value === undefined || value === ""
            ? {}
            : { "data-tab-id": String(value) };
        },
      },
    };
  },
});

/**
 * 生成一个表格 id。
 *
 * `crypto.randomUUID` 在非安全上下文（http 的局域网部署）里不存在，
 * 所以退回 `Math.random` 拼串 —— 这个 id 只需要「同一篇论文里不撞」，
 * 不需要全局唯一，8 位十六进制足够。
 */
function newTableId(): string {
  const raw =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 8)
      : Math.random().toString(16).slice(2, 10);
  return `tab-${raw}`;
}

const emit = defineEmits<{
  (e: "update:modelValue", value: string): void;
  (e: "change"): void;
  (e: "blur"): void;
  /** 格式状态快照（W2-1）：每次事务后发一次，父组件的 Word 式格式条靠它高亮按钮 */
  (e: "format-state", state: EditorFormatState): void;
  /** 查找结果总数（W2-2）：查询词变了 / 文档变了（打字、替换、换章）都会重新报 */
  (e: "find-result", total: number): void;
  /**
   * 用户在正文里刚打出一个 `@`（B4-12）。
   *
   * `pos` 是那个 `@` 在文档里的位置（ProseMirror 节点坐标，不是字符偏移）；
   * 父组件选完文献后要调 `replaceMention(pos, "[n]")` 把它换掉。
   * `coords` 是它的屏幕坐标，父组件用来定位浮层 —— 在编辑器外部算不出来。
   */
  (e: "mention", payload: {
    /** 触发串的起点（`[@` 的 `[` 位置，或裸 `@` 的位置） */
    start: number;
    coords: { left: number; top: number; bottom: number };
  }): void;
  /** 会话期间关键词变化（关键词是正文里 `[@` 之后到光标那一段） */
  (e: "mention-query", payload: { keyword: string }): void;
  /** ↑↓ 移动高亮项 */
  (e: "mention-move", payload: { delta: 1 | -1 }): void;
  /** 回车确认（父组件负责选哪一条并回调 `insertCitationAtMention`） */
  (e: "mention-confirm"): void;
  /** 会话结束（Esc / 关键词越界 / 光标移出） */
  (e: "mention-close"): void;
  /**
   * 点了「插图」（B4-16a）。
   *
   * 由父组件开图库选择器再回调 `insertFigure(src)` —— 编辑器不该知道
   * 「图从哪来」（图库 / 本地上传）这件事，它只负责把一个 `<img>` 放进正文。
   */
  (e: "insert-figure"): void;
  /**
   * 点了「引用图表」（A5）。
   *
   * 由父组件弹「引用什么」的选择浮层再回调 `insertXref(attrs)` ——
   * 编辑器不知道本文有哪些图/表/公式（那要读全篇内容，是页面层的知识）。
   */
  (e: "insert-xref"): void;
  /**
   * 点了正文里的一处交叉引用（A5）。
   *
   * 父组件负责「跳到目标」—— 它知道图/表/公式在哪个 DOM 元素上，
   * 编辑器不知道（目标可能在另一个节点、甚至同一段里）。
   */
  (e: "xref-click", payload: { kind: "fig" | "tab" | "eq"; targetId: string }): void;
  /**
   * 点了「公式」（B4-16b）。
   *
   * 与插图同样交给父组件：编辑器只负责把 `$…$` 源码放进正文，
   * 而「输入 LaTeX、看预览、选行内还是独立」那套 UI 属于页面层。
   */
  (e: "open-math"): void;
  /**
   * 点了正文里的一处引用标记（A1）。
   *
   * `docId` 为 `null` 表示这条引用**未解析**（引用池里没有对应文献）。
   * 父组件据此决定弹「文献卡片」还是弹「这条引用的文献不在库里」。
   */
  (e: "citation-click", payload: {
    docId: string | null;
    /** 该引用节点在文档里的位置；算不出来时为 `null`（此时不提供「移除」）。 */
    pos: number | null;
    coords: { left: number; top: number; bottom: number };
  }): void;
}>();

/**
 * 最近一次「外部传给我们的值」。
 *
 * 用来区分「这次 watch 是外部改的还是自己 update 冒上来的」。
 * 判据必须是「和自己序列化出来的 HTML 比」，不能用一个 boolean 标记 ——
 * 用户在 update 之后紧接着切章，标记来不及复位。
 */
let lastEmitted = "";

const isEmpty = ref(true);

/* ---------------- W2-2（2026-12-20）：正文查找高亮（ProseMirror decoration） ----------------
 *
 * ## 为什么高亮必须是 decoration 而不是改内容
 *
 * decoration 只作用在**视图层**：不进 `editor.getHTML()`、不进保存、不进版本历史。
 * 若把命中包 `<mark>` 进文档，保存一次就把高亮永久写进正文，而且每次查找都让
 * 「有改动未保存」变脏 —— 查找不该是一次编辑。
 *
 * ## 为什么用 ProseMirror 插件而不是在外面挂 ref
 *
 * 事务是同步走插件 `apply` 的：文档一变（打字、替换、换章），插件在同一拍里
 * 把 decoration 重算好。放在外面靠 watcher 追文档变化会慢一帧 —— 连续输入时
 * 高亮会「追不上」光标。
 */
interface FindPluginState {
  decos: DecorationSet;
  total: number;
}

const findKey = new PluginKey<FindPluginState>("editorFind");
/** 最近一次从父组件拿到的查询条件（插件 apply 里拿不到 props，只能读这个） */
let findQueryNow = props.findQuery ?? "";
let findCurrentNow = props.findCurrent ?? 0;

/**
 * 收集文档里的全部命中（跨文本节点也算 —— 高亮覆盖加粗边界时不能漏）。
 * 只比较**单个块**里的文本：命中不跨段落（与 Word 一致）。
 */
function collectMatches(doc: PMNode, query: string): FindMatch[] {
  if (normalizeFindQuery(query) === "") return [];
  const out: FindMatch[] = [];
  doc.descendants((node, pos) => {
    if (!node.isTextblock) return true; // 继续下钻（列表 / 引用 / 表格单元格……）
    const segs: FindSegment[] = [];
    node.forEach((child, offset) => {
      if (child.isText) segs.push({ text: child.text ?? "", pos: pos + 1 + offset });
    });
    if (segs.length > 0) out.push(...findMatchesInSegments(segs, query));
    return false; // 块里的行内节点已手工遍历，不再下钻
  });
  return out;
}

/** 按（文档, 查询词, 当前第几条）算出插件状态：decoration 集合 + 总数。 */
function buildFindState(doc: PMNode, query: string, current: number): FindPluginState {
  const matches = collectMatches(doc, query);
  if (matches.length === 0) return { decos: DecorationSet.empty, total: 0 };
  const decos = matches.map((m, index) =>
    Decoration.inline(m.from, m.to, {
      class: index + 1 === current ? "rich-editor__hit rich-editor__hit--current" : "rich-editor__hit",
    }),
  );
  return { decos: DecorationSet.create(doc, decos), total: matches.length };
}

const findPlugin = new Plugin<FindPluginState>({
  key: findKey,
  state: {
    init: (_config, state) => buildFindState(state.doc, findQueryNow, findCurrentNow),
    apply(tr, prev, _old, newState) {
      const meta = tr.getMeta(findKey) as { query: string; current: number } | undefined;
      if (meta !== undefined) return buildFindState(newState.doc, meta.query, meta.current);
      // 文档变了（打字 / 替换 / 换章）：位置全变了，用最近一次的查询条件重算
      if (tr.docChanged) return buildFindState(newState.doc, findQueryNow, findCurrentNow);
      return prev;
    },
  },
  props: {
    decorations: (state) => findKey.getState(state)?.decos ?? DecorationSet.empty,
  },
});

/**
 * 把上面的 ProseMirror 插件挂进 Tiptap：`extensions` 数组只收 Tiptap 的
 * Extension / Node / Mark —— 直接塞 `Plugin` 类型不过（而且不会生效）。
 */
const FindHighlight = Extension.create({
  name: "editorFindHighlight",
  addProseMirrorPlugins() {
    return [findPlugin];
  },
});

const editor = new Editor({
  content: toEditorHtml(props.modelValue),
  editable: props.editable,
  extensions: [
    StarterKit.configure({
      // 标题只要 1–3 级：论文正文不会用 h4 以下，多开一级就多一个
      // 用户在工具栏里点错的机会，而 Word 导出也只映射这三档
      heading: { levels: [1, 2, 3] },
      // 链接在编辑区点击会跳走，把正在写的稿子顶掉。B4-10 的预览白名单
      // 也没放 `a`，这里先关掉，等真需要时两处一起开
      link: false,
    }),
    /* 表格（B4-16a）。TableKit 一次带上 Table / TableRow / TableCell / TableHeader 四个
       节点 —— 分开注册时漏一个就表现为「能插表但按 Tab 不跳格」这类半坏状态。 */
    TableKit.configure({
      /* A5：把 kit 自带的 Table 关掉，改用下面带 `data-tab-id` 的那个。
         **不能两个都注册** —— 同 `name` 的节点注册两次，Tiptap 直接抛
         「Duplicate extension names found: ['table']」，整个编辑器起不来。 */
      table: false,
    }),
    /* A5：带 id 的表格。
       不注册它的话 `<table data-tab-id>` 里的 id 会在一次 `setContent` 后
       被 schema 丢掉，表现为「存进去有 id、读回来没有」，交叉引用全部变 ?。 */
    TableWithId.configure({
      /* `resizable: false`：拖列宽需要给每个单元格加一个绝对定位的手柄 DOM，
         而论文表格的列宽应当由内容与版式决定（Word 里也是自动分配）。
         开了它只会带来「拖歪了但看不出来」的问题，导出的 Word 里也不会保留。
         —— 这是有意不做，不是漏做。 */
      resizable: false,
      HTMLAttributes: { class: "rich-editor__table" },
    }),
    /* 图片（B4-16a）。`inline: false` 让图独占一行 —— 行内图会被行高挤成
       一条细缝，而论文插图本来就要独立成行（图注另起一段）。
       `data-fig-id` 必须自己加：Image 扩展默认只保留 src/alt/title，
       自定义属性不声明就会被 schema 丢掉 —— 表现为「存进去有 id、读回来没有」，
       而导出 Word（B4-16c）要靠它取原图。 */
    FigureImage.configure({
      inline: false,
      allowBase64: true,
    }),
    /* 引用标记（A1）。inline atom：不可编辑、一次点击选中整块。
       编号仍以文本 `[n]` 存在，后端重排逻辑不必改（见扩展文件头）。 */
    CitationRef,
    /* 交叉引用标记（A5）。与 CitationRef 分开的两个节点，
       理由见 `XrefMark.ts` 文件头（编号来源不同、选择器会互相抢）。 */
    XrefMark,
    /* W2-2：查找高亮的 decoration 插件（见上方 collectMatches / buildFindState） */
    FindHighlight,
  ],
  editorProps: {
    attributes: {
      class: "rich-editor__surface",
      "aria-label": props.ariaLabel,
      role: "textbox",
      "aria-multiline": "true",
      spellcheck: "false",
    },
    /**
     * `[@` 会话期间的按键拦截（A3）。
     *
     * ## 为什么必须在编辑器层拦
     *
     * 关键词在正文里，焦点也在正文里（不像上一版把焦点搬进浮层输入框）。
     * Enter 在正文里的默认行为是**换行** —— 不拦的话回车会在 `[@增材`
     * 后面加一个空段落，正文先脏了，然后浮层才处理。
     *
     * ## 为什么返回 true
     *
     * ProseMirror 的 `handleKeyDown` 返回 true = 这个键我处理了、别再往下传。
     * 返回 false 会让它继续走默认行为（换行 / 移动光标 / 删字）。
     *
     * ## 会话没开时必须返回 false
     *
     * 否则整个编辑器的 Enter、方向键、Esc 都会失效 —— 那是「编辑器坏了」。
     */
    handleKeyDown: (_view, event) => {
      if (mentionSession === null) return false;
      switch (event.key) {
        case "ArrowDown":
        case "ArrowUp": {
          event.preventDefault();
          emit("mention-move", { delta: event.key === "ArrowDown" ? 1 : -1 });
          return true;
        }
        case "Enter": {
          event.preventDefault();
          emit("mention-confirm");
          return true;
        }
        case "Escape": {
          event.preventDefault();
          cancelMention();
          return true;
        }
        case "Backspace": {
          /* 关键词已经空了（光标就在触发串末尾）再退格 = 用户想取消这次插入。
             只删触发串，并把这次退格吃掉 —— 放过去会把前一段的最后一个字删掉。 */
          if (editor.state.selection.from <= mentionSession.end) {
            event.preventDefault();
            cancelMention();
            return true;
          }
          return false;
        }
        default:
          return false;
      }
    },
    /**
     * 点引用标记时通知父组件（A1）。
     *
     * ## 为什么在这里拦，而不是在 `@click` 里判
     *
     * 引用是 inline atom node，点它会**改变选区**（选中整个节点）。
     * 如果放在外层 `@click` 上，会先发生一次「选中 + 光标移动」，
     * 再弹浮层 —— 用户感觉是「点一下，光标跳走了还行」。
     *
     * `handleDOMEvents.mousedown` 在 ProseMirror 处理之前触发，
     * 这里判到 `data-cite-id` 就 `preventDefault`，选区不动，只弹卡片。
     *
     * **只在非编辑态以外的场景也生效**：父组件可能把编辑器设成只读
     * （参考文献章），那时更需要能点开看引用是哪篇。
     */
    handleDOMEvents: {
      mousedown: (view, event) => {
        const target = event.target as HTMLElement | null;

        /* A5：交叉引用。点它应当**跳到目标**（图/表/公式在本文的另一处），
           而不是打开「这条引用指向谁」的卡片 —— 目标是本文里的东西，
           用户要的是「翻过去看看」，不是「看它的元数据」。

           拦截方式与引用一致（`mousedown` + `preventDefault`），
           但**不选中节点**：跳转后焦点要留给目标，选中当前这处没有意义。 */
        const xref = target?.closest?.("span[data-xref-id]") as HTMLElement | null;
        if (xref !== null) {
          if (event.button !== 0 || event.shiftKey) return false;
          emit("xref-click", {
            kind: (xref.getAttribute("data-xref-kind") ?? "fig") as
              | "fig"
              | "tab"
              | "eq",
            targetId: xref.getAttribute("data-xref-id") ?? "",
          });
          event.preventDefault();
          return true;
        }

        const span = target?.closest?.("span[data-cite-id]") as HTMLElement | null;
        if (span === null) return false;
        /* 只在左键、且不是拖选（shift 按下表示用户想扩选）时拦截。
           否则「按住 shift 点引用」会变成扩选失败，那种小毛病很难归因。 */
        if (event.button !== 0 || event.shiftKey) return false;
        const docId = span.getAttribute("data-cite-id");

        /* 顺手把这个节点选中：浮层里的「从引用中移除」需要知道删哪一处。
           同一篇文献可能在正文里被引 5 次，不能按 docId 全删。
           `posAtDOM` 给出该 span 起始的文档位置，atom node 的位置即节点位置。 */
        let pos: number | null = null;
        try {
          /* `posAtDOM(span, 0)` 给出该 span 起始的文档位置；atom node 的
             起始位置就是节点本身的位置，可以直接建 NodeSelection。 */
          pos = view.posAtDOM(span, 0);
          const selection = NodeSelection.create(view.state.doc, pos);
          view.dispatch(view.state.tr.setSelection(selection));
        } catch {
          /* 位置算不出来（DOM 与文档不同步，极少见）时不阻塞弹卡片 ——
             能看是哪篇文献比「能删」更重要。 */
          pos = null;
        }

        const rect = span.getBoundingClientRect();
        emit("citation-click", {
          docId: docId === null || docId === "" ? null : docId,
          pos,
          /* 浮层定位用：父组件算不出这个位置（只有 DOM 知道）。 */
          coords: { left: rect.left, top: rect.top, bottom: rect.bottom },
        });
        event.preventDefault();
        return true;
      },
    },
  },
  onUpdate: ({ editor: instance, transaction }) => {
    const html = fromEditorHtml(instance.getHTML());
    lastEmitted = html;
    isEmpty.value = instance.isEmpty;
    emit("update:modelValue", html);
    emit("change");
    detectMention(instance, transaction);
    /* 触发之后每次文档变化都要重算关键词 —— 用户正在正文里打 `[@增材`，
       那两个字是真的写进文档的（见 mentionSession 的注释）。 */
    syncMentionKeyword(instance);
  },
  onBlur: () => {
    emit("blur");
  },
});

isEmpty.value = editor.isEmpty;

/* ---------------- W2-2（2026-12-20）：查找 — 与父组件的同步 / 替换 ----------------
 *
 * 父组件（PaperView 的查找栏）持 `findQuery` / `findCurrent`，这边两件事：
 *   ① watcher：把 props 写进 closure（插件 apply 读它）→ dispatch 一个只带 meta 的
 *      空事务让插件立刻重算 → 滚到当前命中；
 *   ② 替换：replaceCurrent / replaceAll 直接改文档（一次事务 = 撤销栈里一步）。
 *
 * 为什么「当前第几条」不在这里管：当前条是 UI 状态（用户按的「下一处」），
 * 放父组件；这里只负责「按给定的 query/current 画出来」。
 */
let lastFindTotal = -1;

/** 把插件里最新的总数报给父组件（只在变化时报，避免每次打字都 emit） */
function syncFindEmit(): void {
  const total = findKey.getState(editor.state)?.total ?? 0;
  if (total !== lastFindTotal) {
    lastFindTotal = total;
    emit("find-result", total);
  }
}

/** 把当前命中（第 findCurrent 条）滚进视野 —— 长章节里不滚等于没跳 */
function scrollToCurrentMatch(): void {
  const query = findQueryNow;
  const current = findCurrentNow;
  if (normalizeFindQuery(query) === "" || current < 1) return;
  const match = collectMatches(editor.state.doc, query)[current - 1];
  if (match === undefined) return;
  try {
    const { node } = editor.view.domAtPos(match.from);
    const el = node.nodeType === Node.TEXT_NODE ? node.parentElement : (node as HTMLElement);
    el?.scrollIntoView({ block: "center", behavior: "smooth" });
  } catch {
    /* 文档与 DOM 短暂不同步时忽略：滚动是锦上添花，不该抛错打断输入 */
  }
}

watch(
  () => [props.findQuery ?? "", props.findCurrent ?? 0] as const,
  ([query, current]) => {
    findQueryNow = query;
    findCurrentNow = current;
    // 空事务 + meta：只让插件的 apply 重算 decoration，不产生历史记录
    editor.view.dispatch(editor.state.tr.setMeta(findKey, { query, current }));
    scrollToCurrentMatch();
  },
);

/**
 * 替换当前这一处（W2-2）。返回是否替换成功（false = 当前没有可替换的命中）。
 * 替换后文档变了 → 插件重算、父组件收到新的总数（`find-result`）。
 */
function replaceCurrent(replacement: string): boolean {
  if (!props.editable) return false;
  const match = collectMatches(editor.state.doc, findQueryNow)[findCurrentNow - 1];
  if (match === undefined) return false;
  const tr = editor.state.tr;
  if (replacement === "") tr.delete(match.from, match.to);
  else tr.insertText(replacement, match.from, match.to);
  editor.view.dispatch(tr);
  return true;
}

/**
 * 替换全部（W2-2）。返回替换了几处（0 = 没有命中）。
 *
 * 一次事务里**从后往前**改：先改前面的会让后面命中的位置全部失效。
 * 一次事务 = 撤销栈里一步（用户 Ctrl+Z 一次全部回来，而不是按几十次）。
 */
function replaceAll(replacement: string): number {
  if (!props.editable) return 0;
  const matches = collectMatches(editor.state.doc, findQueryNow);
  if (matches.length === 0) return 0;
  const tr = editor.state.tr;
  for (let i = matches.length - 1; i >= 0; i -= 1) {
    const m = matches[i];
    if (replacement === "") tr.delete(m.from, m.to);
    else tr.insertText(replacement, m.from, m.to);
  }
  editor.view.dispatch(tr);
  return matches.length;
}

// 挂载就报一次（切「大纲」再切回正文会重建编辑器实例 —— 父组件的总数不能停在旧值）
syncFindEmit();

/**
 * 外部值 → 编辑器。
 *
 * `setContent(..., false)` 的第二个参数是 `emitUpdate`，必须为 false：
 * 不关的话外部赋值会再触发一次 `onUpdate`，父组件收到一个「自己刚发出去的值」，
 * 于是标脏逻辑把切章误判成用户改动（PaperView 里就会出现「切章后立刻提示未保存」）。
 *
 * 比较用 `getHTML()` 而不是 `getJSON()`：存储层就是 HTML 字符串，
 * 比 JSON 少一次序列化，且判据与存储完全一致。
 */
watch(
  () => props.modelValue,
  (next) => {
    const incoming = fromEditorHtml(String(next ?? ""));
    if (incoming === lastEmitted) return; // 自己冒上去的，不回灌
    if (incoming === fromEditorHtml(editor.getHTML())) return; // 值没变
    editor.commands.setContent(toEditorHtml(incoming), { emitUpdate: false });
    isEmpty.value = editor.isEmpty;
    lastEmitted = incoming;
  },
);

watch(
  () => props.editable,
  (next) => {
    editor.setEditable(next);
  },
);

onBeforeUnmount(() => {
  editor.destroy();
});

/* ---------------- 工具栏状态 ---------------- */

/**
 * Tiptap 的 active 状态与选区**不在响应式系统里**，靠 `transaction` 事件驱动重算。
 *
 * 一个计数器同时服务两件事：工具栏高亮，以及父组件的「有没有选中一段」
 * （改写按钮的可用态）。分成两个 ref 的话，忘同步一处就会出现
 * 「选了字但按钮还是灰的」。
 */
const version = ref(0);
editor.on("transaction", () => {
  version.value += 1;
  // W2-2：文档变化（打字 / 替换 / 换章）后命中总数会变，变了就报给父组件
  syncFindEmit();
});

/** 选区版本号：父组件读它来让「有无选区」的 computed 失效。 */
const selectionVersion = computed(() => version.value);

/* ---------------- `@` 触发引用（B4-12） ---------------- */

/**
 * 检测「用户刚打出一个 `@`」。
 *
 * ## 为什么要看 step map，而不是只看「光标前是 @」
 *
 * 光标前是 `@` 有四种来源，只有第一种该弹窗：
 *
 * 1. 用户刚敲的 → 弹；
 * 2. 用户把光标移到一个已有的 `@` 后面（方向键、点击）→ 不弹
 *    （否则「按右方向键经过 @」会反复弹窗，非常烦）；
 * 3. 粘贴进来的文本里带 `@` → 不弹（用户粘的是内容，不是想插引用）；
 * 4. 程序化设置正文（`setContent`）→ 不弹。
 *
 * `transaction.steps` 里每个 step 的 `getMap()` 给出「旧范围 → 新范围」，
 * 纯插入时 `newEnd - newStart > 0`。判「这次插入的**正好是** `@` 这一个字符、
 * 且位置就在光标前」就能把第 1 种与其余三种分开。
 *
 * 粘贴那种情况也顺带被排除：粘贴会一次性插入多个字符，
 * `newEnd - newStart > 1` 不等于 1，判据不成立。
 */
// 参数类型用 `@tiptap/core` 的 Editor：`onUpdate` 回调给的是 core 实例，
// 而 `@tiptap/vue-3` 的 Editor 是它的响应式子类 —— 两者运行时是同一个对象，
// 但 TS 认为父类不能赋给子类，签名写 core 的才不会报
function detectMention(instance: CoreEditor, transaction: Transaction): void {
  if (!props.editable) return;
  const { from, empty } = instance.state.selection;
  // 位置 1 是第一个段落的内容起点，`from` 至少是 2 才可能「前面有一个字符」
  if (!empty || from < 2) return;

  /* A3：`[@` 与 `@` 两种触发都认。用 `[@` 的人是从 LaTeX / BibTeX 过来的，
     那个组合在正文里几乎不可能自然出现，所以它比裸 `@` 更明确。 */
  const charBefore = instance.state.doc.textBetween(from - 1, from);
  const isBracketAt = charBefore === "@" && from >= 3
    && instance.state.doc.textBetween(from - 2, from - 1) === "[";
  if (charBefore !== "@") return;
  // `[@` 的起点是 `[` 的位置；裸 `@` 的起点就是 `@` 自己
  const triggerStart = isBracketAt ? from - 2 : from - 1;

  // `@` 必须在**词首**（前一个字符是空白 / 标点 / 段落开头）。
  //
  // 不加这条的话，写邮箱地址 `wang@example.com` 打到 `@` 会弹浮层，
  // 然后接下去打的每一个字母都进搜索框 —— 正文里一个字都写不进去。
  // 论文正文里极少需要打 `@`，但「极少」不等于「不会」，而这个错法对用户来说
  // 是「编辑器坏了」，不是「有个小问题」。
  /* `[@` 自带边界（`[` 就是个定界符），不再要求前一个字符是空白/标点；
     裸 `@` 仍然要求，否则邮箱地址 `wang@example.com` 会把编辑器锁死。 */
  if (!isBracketAt && triggerStart >= 1) {
    const prev = instance.state.doc.textBetween(triggerStart - 1, triggerStart);
    // 半角空白 + 中英文常用标点。前一个字符是字母 / 数字 / 汉字都不触发
    if (prev !== "" && !/[\s,.;:!?，。、；：！？（）()【】\[\]"'“”‘’]/.test(prev)) return;
  }

  let justTyped = false;
  transaction.steps.forEach((step) => {
    step.getMap().forEach((_oldStart, _oldEnd, newStart, newEnd) => {
      if (newEnd - newStart === 1 && newStart === from - 1) justTyped = true;
    });
  });
  if (!justTyped) return;

  /* 坐标只能在这里算（父组件拿不到 view）。浮层定位要用。
     `start` = 触发串的起点（`[@` 的 `[`，或裸 `@` 自己），`end` = 触发串之后。 */
  const coords = instance.view.coordsAtPos(from);
  mentionSession = { start: triggerStart, end: from };
  emit("mention", {
    start: triggerStart,
    coords: { left: coords.left, top: coords.top, bottom: coords.bottom },
  });
}

/* ---------------- `[@` 内联过滤（A3） ----------------
 *
 * ## 为什么关键词放在正文里，而不是弹层里的输入框
 *
 * 这是 A3 与 B4-12 那版的本质区别。上一版弹层自己带一个 `<input>`，
 * 打开后把焦点搬过去 —— 用户要先「离开正文」再打字。
 *
 * 现在关键词就是正文里 `[@` 后面那几个字符：用户一直没离开写作流，
 * 打完直接回车。**而且它对中文输入法是天然正确的** ——
 * 拼音组合出来的汉字会先落进文档，`doc.textBetween` 读到的是最终汉字。
 *
 * 反过来说：如果用 `handleTextInput` 吞掉按键再自己拼关键词，
 * 中文输入根本进不来（`handleTextInput` 在 IME 组合期间不触发），
 * 而本项目的文献标题全是中文。**这条决定了实现方式必须是「读文档」而不是「抢输入」。**
 *
 * ## 会话什么时候结束
 *
 * - 光标移到触发串之前（用户点回去了）
 * - 关键词里出现换行（用户回车换行了，那是要接着写字，不是要插引用）
 * - 关键词太长（40 字；再长就不是在找文献，是在写句子）
 * - Esc / 选中一篇 / 正文被整篇替换
 */
let mentionSession: { start: number; end: number } | null = null;

/** 关键词最多这么长。超过就当成「用户其实想接着写字」。 */
const MENTION_KEYWORD_MAX = 40;

function syncMentionKeyword(instance: CoreEditor): void {
  if (mentionSession === null) return;
  const { from, empty } = instance.state.selection;

  /* 选区不空 / 光标跑到了触发串左边 → 会话作废。
     `textBetween` 在 from > to 时返回空串，那会让浮层显示成全量列表，
     看起来像「浮层卡住了」。 */
  if (!empty || from < mentionSession.end) {
    endMentionSession();
    return;
  }

  const keyword = instance.state.doc.textBetween(
    mentionSession.end,
    from,
    "\n",
    "\n",
  );
  if (keyword.includes("\n") || keyword.length > MENTION_KEYWORD_MAX) {
    endMentionSession();
    return;
  }
  emit("mention-query", { keyword });
}

/** 结束会话但**不动正文**（父组件据此关浮层）。 */
function endMentionSession(): void {
  if (mentionSession === null) return;
  mentionSession = null;
  emit("mention-close");
}

/**
 * 取消：删掉触发串与已输入的关键词。
 *
 * 为什么删：用户按 Esc 的意思是「算了，不引了」。留着 `[@增材` 在正文里
 * 是个没人看得懂的残留，而他得自己回去逐个删。删掉之后 Ctrl+Z 能退回来。
 */
function cancelMention(): void {
  const session = mentionSession;
  mentionSession = null;
  if (session === null) return;
  const to = editor.state.selection.from;
  editor
    .chain()
    .focus()
    .deleteRange({ from: session.start, to: Math.max(session.end, to) })
    .run();
  emit("mention-close");
}

/**
 * 在会话范围内插入引用标记，替换掉 `[@关键词`。
 *
 * 与 `insertCitationRef` 的区别：那个插在**当前光标**处，
 * 这个替换**一段范围**（触发串 + 关键词），因为那段文字不该留在正文里。
 */
function insertCitationAtMention(
  docId: string | null,
  index: number,
  unresolved = false,
): void {
  const session = mentionSession;
  mentionSession = null;
  if (session === null) {
    emit("mention-close");
    return;
  }
  const to = Math.max(session.end, editor.state.selection.from);
  editor
    .chain()
    .focus()
    .insertContentAt(
      { from: session.start, to },
      [
        { type: "citationRef", attrs: { docId, index, unresolved } },
        { type: "text", text: " " },
      ],
      { updateSelection: true },
    )
    .run();
  emit("mention-close");
}

/** 会话还开着吗（父组件偶尔要问，例如保存前收尾）。 */
function isMentionActive(): boolean {
  return mentionSession !== null;
}

/**
 * 把那个 `@` 换成引用标记；`text` 为空串时等于删掉它。
 *
 * 用 `insertContentAt` 覆盖 `[pos, pos+1)` 而不是「删 @ 再插标记」：
 * 两步之间会留下一个多余的事务，Undo 时要按两次才退掉一次插入。
 *
 * ## 为什么取消（Esc）也要调它
 *
 * 用户打 `@` 的意图是「插引用」。取消之后如果 `@` 留在正文里，
 * 那是一个**只对他自己有意义**的字符 —— 下一句还得先回去删掉它。
 * 删掉是干净的，而且 Ctrl+Z 能退回来。
 *
 * 副作用可控的原因：`detectMention` 要求 `@` 在词首，
 * 所以「用户真想打 @ 这个符号」（邮箱、@某某）根本不会开浮层，也就不会被删。
 */
function replaceMention(pos: number, text: string): void {
  if (!props.editable) return;
  const size = editor.state.doc.content.size;
  if (pos < 1 || pos + 1 > size) return;
  if (text === "") {
    editor.chain().focus().deleteRange({ from: pos, to: pos + 1 }).run();
    return;
  }
  editor
    .chain()
    .insertContentAt({ from: pos, to: pos + 1 }, { type: "text", text })
    .focus()
    .setTextSelection(pos + text.length)
    .run();
}

/** 当前光标位置（父组件要在插入前知道插到哪）。 */
function getCaretPos(): number {
  return editor.state.selection.from;
}

const canUndo = computed(() => {
  void version.value;
  return editor.can().undo();
});
const canRedo = computed(() => {
  void version.value;
  return editor.can().redo();
});

function isActive(name: string, attrs?: Record<string, unknown>): boolean {
  void version.value;
  return editor.isActive(name, attrs);
}

/** 当前块级格式：给「正文 / 标题」下拉显示用。 */
const blockLabel = computed(() => {
  void version.value;
  for (const level of [1, 2, 3] as const) {
    if (editor.isActive("heading", { level })) return `H${level}`;
  }
  if (editor.isActive("blockquote")) return "引用";
  if (editor.isActive("bulletList")) return "无序";
  if (editor.isActive("orderedList")) return "有序";
  return "正文";
});

function setHeading(level: 0 | 1 | 2 | 3): void {
  if (level === 0) {
    editor.chain().focus().setParagraph().run();
    return;
  }
  editor.chain().focus().toggleHeading({ level }).run();
}

/* ---------------- 表格与插图（B4-16a） ---------------- */

/**
 * 是否在表格里。
 *
 * 决定工具栏第二排出不出「加行 / 删列」—— 不在表格里时那一排全是灰的，
 * 常驻显示只会让工具栏变长，而这张页面最缺的就是纵向空间。
 */
const inTable = computed(() => {
  void version.value;
  return editor.isActive("table");
});

/**
 * 插表格。
 *
 * ## 为什么默认 3×3 而不是弹「几行几列」
 *
 * 论文里最常见的表格是 3–5 列的小表。弹一个「行数 / 列数」对话框，
 * 用户要先想清楚再填，而插错了加行加列只要一次点击。
 * 先给一个能立刻改的骨架，比先问三个数字快。
 *
 * 表头行默认带上（`withHeaderRow: true`）：学术表格几乎都要表头，
 * 不带的话用户还得手动把第一行转成 `th`，而界面上没有这个入口。
 *
 * ## A5 起一次性产出「表注 + 表」
 *
 * 三件事一起做，缺一件这张表就用不上交叉引用：
 *
 * 1. **表注在表上方**（学术规范，与图注相反）。不产出的话用户不会想到要写，
 *    于是这张表永远没有号、永远不能被「见表 2」引用 —— 而界面上的插入按钮
 *    看起来是成功的。
 * 2. **`data-tab-id`** 是交叉引用的唯一联系（见 `TableWithId` 的注释）。
 * 3. **表注文字先写「表 1」占位**，父组件插完立刻跑重排把它改对
 *    （与插图同一套做法，见 `PaperView` 的 `insertFigure`）。
 *
 * 走 `insertContent` 而不是 `insertTable` 命令：命令只插表格，插不了前面那段表注。
 * 拼 HTML 一次插进去，用户看到的就是「表注 + 空表」这个完整结构。
 */
function insertTable(): void {
  if (!props.editable) return;
  const html =
    `<p>表 1 · </p>` +
    `<table data-tab-id="${newTableId()}">` +
    `<tbody>` +
    `<tr><th></th><th></th><th></th></tr>` +
    `<tr><td></td><td></td><td></td></tr>` +
    `<tr><td></td><td></td><td></td></tr>` +
    `</tbody></table>`;
  editor.chain().focus().insertContent(html).run();
}

function addRow(): void {
  editor.chain().focus().addRowAfter().run();
}

function addColumn(): void {
  editor.chain().focus().addColumnAfter().run();
}

function deleteRow(): void {
  editor.chain().focus().deleteRow().run();
}

function deleteColumn(): void {
  editor.chain().focus().deleteColumn().run();
}

function deleteTable(): void {
  editor.chain().focus().deleteTable().run();
}

/* ---------------- W2-1（2026-12-19）：把格式动作暴露给外部格式条 ----------------
 *
 * 论文页的 Word 式格式条在 `PaperView` 顶部。它只做两件事：
 *   1. 读 `format-state` 事件（快照）决定哪个按钮高亮；
 *   2. 调这里 expose 出去的方法改格式。
 *
 * 为什么要这层小函数而不是把 `editor` 实例整个漏出去：见文件头注释第 4 条 ——
 * 调用点一旦能拼 `editor.chain().focus()...`，Tiptap 大版本升级就满地改。 */
function toggleBold(): void {
  editor.chain().focus().toggleBold().run();
}

function toggleItalic(): void {
  editor.chain().focus().toggleItalic().run();
}

function toggleUnderline(): void {
  editor.chain().focus().toggleUnderline().run();
}

function toggleBulletList(): void {
  editor.chain().focus().toggleBulletList().run();
}

function toggleOrderedList(): void {
  editor.chain().focus().toggleOrderedList().run();
}

function toggleBlockquote(): void {
  editor.chain().focus().toggleBlockquote().run();
}

function undo(): void {
  editor.chain().focus().undo().run();
}

function redo(): void {
  editor.chain().focus().redo().run();
}

/**
 * 格式快照（W2-1）：每个事务后重新算一次并发给父组件。
 *
 * 放在 `deleteTable` 之后：它依赖的 `blockLabel / isActive / canUndo / canRedo / inTable`
 * 都在上面定义完了（`const` 有暂时性死区，放在前面会 ReferenceError）。
 */
const formatState = computed<EditorFormatState>(() => ({
  block: blockLabel.value as BlockKind,
  bold: isActive("bold"),
  italic: isActive("italic"),
  underline: isActive("underline"),
  bulletList: isActive("bulletList"),
  orderedList: isActive("orderedList"),
  blockquote: isActive("blockquote"),
  canUndo: canUndo.value,
  canRedo: canRedo.value,
  inTable: inTable.value,
}));

watch(
  formatState,
  (state) => emit("format-state", state),
  { immediate: true },
);

/**
 * 在光标处插入一张图 + 图注。
 *
 * `src` 传的是**降采样后的 dataURL**（见 `utils/imageInline.ts`），
 * 原图留在图库里 —— 正文是 DB 的 TEXT 列，而版本历史（B4-8）每一版都存全文，
 * 直接塞原图会让单章内容到几 MB、20 个版本就是几十 MB。
 *
 * 图号先写 `图 1`，父组件插入完会立刻跑一次全篇重排把它改对
 * （见 `utils/figureCaption.ts`）。
 */
function insertFigure(payload: { src: string; alt: string; figureId: string | null }): void {
  if (!props.editable) return;
  const figAttr =
    payload.figureId === null ? "" : ` data-fig-id="${payload.figureId}"`;
  const alt = payload.alt.replace(/"/g, "&quot;").replace(/</g, "&lt;");
  // 块级图不包 `<p>`：Image 是块节点，包了也会被 ProseMirror 规范掉（详见
  // `utils/figureCaption.ts` 的 `insertFigureHtml` 注释）
  const html = `<img src="${payload.src}" alt="${alt}"${figAttr}><p>图 1 · ${alt}</p>`;
  editor.chain().focus().insertContent(html).run();
}

/**
 * 在光标处插入公式源码（B4-16b）。
 *
 * ## 为什么行内走 `insertText`、独立走 `insertContent`
 *
 * 行内公式就是**普通字符** `$x$` —— 用 `insertContent` 传字符串会被当 HTML
 * 解析（`<` 在公式里很常见，`x < y` 会吞掉后半截，B4-11 踩过）。
 *
 * 独立公式必须独占一段才能被编号（见 `paperMath.renderSectionMath` 的判据），
 * 所以要传块级 HTML `<p>$$…$$</p>` —— ProseMirror 会因此拆分当前段落。
 */
function insertMath(latex: string, display: boolean): void {
  if (!props.editable) return;
  const body = normalizeLatexInput(latex);
  if (body === "") return;
  if (display) {
    // 必须转义：`insertContent` 收字符串时会当 HTML 解析，而公式里
    // `x < y`、`a & b` 太常见 —— 不转义会把 `<` 之后的半个公式吞掉
    // （B4-11 的 `a<b` 踩过同一个坑）
    /* A5：独立公式带一个自动生成的 `{#label}`。没有它这个公式不能被
       交叉引用（「式 (5)」找不到目标）。`{#…}` 在 `$$` 外面，
       渲染时会被丢掉，作者在预览里看到的仍是干净的公式。 */
    editor.chain().focus().insertContent(`<p>$$${escapeHtml(body)}$$ {#${newEqLabel()}}</p>`).run();
    return;
  }
  insertText(`$${body}$`);
}

/* ---------------- 对外方法 ---------------- */

/**
 * 聚焦并把光标移到文末。
 *
 * 为什么不是「聚焦并恢复上次位置」：切章、生成完、回滚之后，
 * 上次位置属于**上一章**，恢复过去会把光标塞进一个语义不对的位置。
 * 移到末尾是唯一在所有场景下都说得通的选择。
 */
function focusEnd(): void {
  editor.chain().focus("end").run();
}

/** 当前文档纯文本（段落用 `\n\n` 分隔），给字数与 diff 用。 */
function getPlainText(): string {
  return htmlToPlain(editor.getHTML());
}

/** 选中的纯文本。没有选区时返回空串。 */
function getSelectionPlain(): string {
  const { from, to } = editor.state.selection;
  if (from === to) return "";
  return editor.state.doc.textBetween(from, to, "\n", "\n");
}

/**
 * 选区在**文档里的位置**（ProseMirror 的 `from` / `to`）。
 *
 * 注意它不是字符偏移：ProseMirror 的位置把每个节点的开闭标签也算一格，
 * 所以 `from` 会比「第 n 个字」大一点。**不要拿它去 slice 字符串**，
 * 只能原样交给 `getTextAt` / `replaceRange`。
 */
function getSelectionRange(): { from: number; to: number } | null {
  const { from, to } = editor.state.selection;
  if (from === to) return null;
  return { from, to };
}

/** 取文档中某段位置的纯文本（给锚点校验用）。 */
function getTextAt(from: number, to: number): string {
  const size = editor.state.doc.content.size;
  if (from < 0 || to > size || from >= to) return "";
  return editor.state.doc.textBetween(from, to, "\n", "\n");
}

/**
 * 用一段**纯文本**替换文档中的某段位置。
 *
 * `insertContentAt` 的第二参给 `{ type: "text" }` 而非裸字符串：
 * 裸字符串会被当 HTML 解析，改写结果里只要有一个 `<` 就会被吃掉半句。
 * 文本里的 `\n` 要显式转成硬换行节点，否则会被压成一个空格。
 */
function replaceRange(from: number, to: number, text: string): void {
  if (!props.editable) return;
  const lines = String(text ?? "").split("\n");
  const content: Array<Record<string, unknown>> = [];
  lines.forEach((line, index) => {
    if (index > 0) content.push({ type: "hardBreak" });
    if (line !== "") content.push({ type: "text", text: line });
  });
  if (content.length === 0) return;
  editor
    .chain()
    .focus()
    .insertContentAt({ from, to }, content, { updateSelection: true })
    .run();
}

/**
 * 在光标处插入纯文本（引用标记 `[n]` 走这里）。
 *
 * ## 为什么传 `{ type: "text" }` 而不是直接给字符串
 *
 * Tiptap 的 `insertContent("a<b")` 会把参数**当 HTML 解析**：正文里写完
 * `a<b` 再插一个 `[1]`，`<b` 会被吞掉。传节点对象则明确声明「这是一段文本」。
 *
 * 插入后光标默认落在插入内容之后（ProseMirror 的 `insertContent` 行为），
 * 所以连点两次「插入到光标处」得到的是 `[1][2]`，不会叠在同一处。
 */
/**
 * 把浏览器选区同步进 ProseMirror 的 state。
 *
 * ## 为什么必须做这一步（浏览器实测抓出来的）
 *
 * ProseMirror 的选区有两份：**DOM 的**（`window.getSelection()`）和
 * **state 里的**（`editor.state.selection`）。用户点进正文时，DOM 选区立刻变，
 * state 要等 ProseMirror 的 `selectionchange` 处理才跟上 —— 通常是一帧，
 * 但如果点击来自脚本派发（自动化、或"点一下按钮顺带聚焦"），
 * 这个同步会晚一拍。
 *
 * 晚一拍的后果很具体：`insertText` 读 `state.selection` 拿到的是**上一次**的位置
 * （比如刚才在段末打完字的位置），于是「插入到光标处」把 `[1]` 追加到了段尾，
 * 而用户明明点在了段中。界面上看起来完全正常 —— 只有比对插入位置才发现。
 *
 * `posAtDOM` 是 ProseMirror 的公开 API，能把「DOM 节点 + 偏移」换算成文档位置，
 * 拿它反查比等同步可靠。
 */
function syncSelectionFromDom(): void {
  const selection = window.getSelection();
  if (selection === null || selection.rangeCount === 0) return;
  const node = selection.anchorNode;
  if (node === null || !editor.view.dom.contains(node)) return;
  try {
    const pos = editor.view.posAtDOM(node, selection.anchorOffset);
    editor.commands.setTextSelection(pos);
  } catch {
    // 位置算不出来（节点刚被替换等）就保持原样：
    // 宁可插在 state 里的选区，也不要抛错打断整个插入动作
  }
}

function insertText(text: string): void {
  if (!props.editable) return;
  syncSelectionFromDom();
  // 用 `insertContentAt` 明确给位置，不用 `chain().insertContent()`：
  // 后者依赖 state 选区，而 state 可能比 DOM 慢一拍（见上）
  const { from, to } = editor.state.selection;
  editor
    .chain()
    .focus()
    .insertContentAt({ from, to }, { type: "text", text }, { updateSelection: true })
    .run();
}

/**
 * 插入一处引用标记（A1）。
 *
 * ## 为什么不用 `insertText`
 *
 * `[1]` 只是两个字符，删掉它引用池不知道、点它没有反应。改成带
 * `data-cite-id` 的 inline atom node 之后，引用能指认自己是哪篇文献。
 *
 * ## 编号从哪来
 *
 * 由调用方（`PaperView`）按**当前引用池位置**算好传进来 —— 编辑器不知道
 * 池长什么样，也不该知道。重排编号仍由后端做，它扫的是文本 `[n]`，
 * 而本节点的文本就是 `[n]`，所以后端一行都不用改。
 *
 * 未解析（池里没有对应文献）时把 `docId` 传 `null`，视觉上会变灰底。
 */
function insertCitationRef(docId: string | null, index: number, unresolved = false): void {
  if (!props.editable) return;
  syncSelectionFromDom();
  /* 用 `insertContentAt` 明确给位置，理由同 `insertText`：
     state 的选区可能比 DOM 慢一拍，靠 `chain().insertContent()` 会插错地方。 */
  const { from, to } = editor.state.selection;
  editor
    .chain()
    .focus()
    .insertContentAt(
      { from, to },
      [
        { type: "citationRef", attrs: { docId, index, unresolved } },
        /* 补一个空格：连着插两条时 `[1][2]` 的边界分不清，
           而合写成 `[1,2]` 还是分开写是用户的选择，不该由扩展替他决定。 */
        { type: "text", text: " " },
      ],
      { updateSelection: true },
    )
    .run();
}

/**
 * 删掉指定位置的引用节点（A1，供浮层的「从引用中移除」用）。
 *
 * ## 为什么按位置删，不按 docId
 *
 * 同一篇文献可能在正文里被引 5 次。按 `docId` 删会把 5 处一起删掉，
 * 而用户只点了其中一个。
 *
 * ## 为什么返回布尔
 *
 * 位置失效（用户点了卡片、但在此之前又改动了正文）时要如实告诉调用方，
 * 让它提示「引用已变化，请重新点一次」，而不是静默什么也没发生。
 */
function removeCitationAt(pos: number): boolean {
  if (!props.editable) return false;
  const node = editor.state.doc.nodeAt(pos);
  if (node === null || node.type.name !== "citationRef") return false;
  editor
    .chain()
    .focus()
    /* `deleteRange` 而不是 `deleteSelection`：选区可能已被用户改掉，
       位置是调用方确认过的那一处。 */
    .deleteRange({ from: pos, to: pos + node.nodeSize })
    .run();
  return true;
}

/** 整篇替换内容（生成结果落地用）。会走一次 `onUpdate`，父组件正常收到。 */function replaceDocument(content: string): void {
  editor.commands.setContent(toEditorHtml(content));
  editor.commands.focus("end");
}

const rootRef = ref<HTMLElement | null>(null);

// `defineExpose` 只能调一次：写两次是后一次整体覆盖前一次，
// 表现为「focusEnd 那些方法在父组件里全变 undefined」且编译不报错
defineExpose({
  focusEnd,
  getPlainText,
  getSelectionPlain,
  getSelectionRange,
  getTextAt,
  replaceRange,
  insertText,
  insertCitationRef,
  insertCitationAtMention,
  cancelMention,
  isMentionActive,
  removeCitationAt,
  replaceDocument,
  replaceMention,
  getCaretPos,
  insertTable,
  insertFigure,
  insertMath,
  /* W2-1：Word 式格式条（在 PaperView 顶部）调的格式动作 */
  setHeading,
  toggleBold,
  toggleItalic,
  toggleUnderline,
  toggleBulletList,
  toggleOrderedList,
  toggleBlockquote,
  undo,
  redo,
  addRow,
  addColumn,
  deleteRow,
  deleteColumn,
  deleteTable,
  /* W2-2：查找栏调的两个替换动作（查找词 / 当前条走 props，不在这里传） */
  replaceCurrent,
  replaceAll,
  /** A5：插入一处交叉引用。父组件从浮层里选定目标后调它。 */
  insertXref: (attrs: { kind: "fig" | "tab" | "eq"; targetId: string; number?: number }) => {
    if (!props.editable) return;
    editor.chain().focus().insertXref(attrs).run();
  },
  inTable,
  /** 选区版本号（非响应式选区靠它驱动父组件重算） */
  selectionVersion,
  /** 编辑器是不是还持有焦点（改写面板关掉后要判断要不要抢回焦点） */
  isFocused: () => editor.isFocused,
  rootRef,
});
</script>

<template>
  <div class="rich-editor" :class="{ 'is-readonly': !editable }">
    <div v-if="editable && !hideToolbar" class="rich-editor__toolbar" role="toolbar" aria-label="正文格式">
      <button
        v-for="item in [
          { level: 0 as const, text: '正文' },
          { level: 1 as const, text: 'H1' },
          { level: 2 as const, text: 'H2' },
          { level: 3 as const, text: 'H3' },
        ]"
        :key="`h-${item.level}`"
        type="button"
        class="rich-editor__btn rich-editor__btn--block"
        :class="{ 'is-active': blockLabel === (item.level === 0 ? '正文' : `H${item.level}`) }"
        @click="setHeading(item.level)"
      >
        {{ item.text }}
      </button>

      <span class="rich-editor__sep" aria-hidden="true" />

      <button
        type="button"
        class="rich-editor__btn"
        :class="{ 'is-active': isActive('bold') }"
        title="加粗 (Ctrl+B)"
        @click="toggleBold()"
      >
        <strong>B</strong>
      </button>
      <button
        type="button"
        class="rich-editor__btn"
        :class="{ 'is-active': isActive('italic') }"
        title="斜体 (Ctrl+I)"
        @click="toggleItalic()"
      >
        <em>I</em>
      </button>
      <button
        type="button"
        class="rich-editor__btn"
        :class="{ 'is-active': isActive('underline') }"
        title="下划线 (Ctrl+U)"
        @click="toggleUnderline()"
      >
        <u>U</u>
      </button>

      <span class="rich-editor__sep" aria-hidden="true" />

      <button
        type="button"
        class="rich-editor__btn"
        :class="{ 'is-active': isActive('bulletList') }"
        title="无序列表"
        @click="toggleBulletList()"
      >
        • 列表
      </button>
      <button
        type="button"
        class="rich-editor__btn"
        :class="{ 'is-active': isActive('orderedList') }"
        title="有序列表"
        @click="toggleOrderedList()"
      >
        1. 列表
      </button>
      <button
        type="button"
        class="rich-editor__btn"
        :class="{ 'is-active': isActive('blockquote') }"
        title="引用块"
        @click="toggleBlockquote()"
      >
        引用
      </button>

      <span class="rich-editor__sep" aria-hidden="true" />

      <!-- 表格（B4-16a）。插表按钮常驻；行列操作只在表格里出现 ——
           不在表格里时那一排全是灰的，常驻只会把工具栏撑长。 -->
      <button type="button" class="rich-editor__btn" title="插入 3×3 表格（带表头）" @click="insertTable">
        表格
      </button>
      <button type="button" class="rich-editor__btn" title="插入图库里的图" @click="emit('insert-figure')">
        插图
      </button>
      <!-- 公式（B4-16b）：v3 定「不做所见即所得面板」，正文里存的是 LaTeX
           源码，渲染在预览与导出时做。按钮只负责开输入框。 -->
      <button type="button" class="rich-editor__btn" title="插入公式（LaTeX 源码）" @click="emit('open-math')">
        公式
      </button>
      <!-- 交叉引用（A5）。开一个「引用什么」的选择浮层，由父组件列出本文
           已有的图 / 表 / 公式 —— 编辑器不该知道它们从哪来（图库？表格？），
           它只负责把选中的目标变成一个 xref 节点。 -->
      <button
        type="button"
        class="rich-editor__btn"
        title="插入交叉引用（图 / 表 / 公式）"
        @click="emit('insert-xref')"
      >
        引用图表
      </button>
      <template v-if="inTable">
        <span class="rich-editor__sep" aria-hidden="true" />
        <button type="button" class="rich-editor__btn" title="在下方加一行" @click="addRow">＋行</button>
        <button type="button" class="rich-editor__btn" title="在右侧加一列" @click="addColumn">＋列</button>
        <button type="button" class="rich-editor__btn" title="删除当前行" @click="deleteRow">－行</button>
        <button type="button" class="rich-editor__btn" title="删除当前列" @click="deleteColumn">－列</button>
        <button type="button" class="rich-editor__btn" title="删除整个表格" @click="deleteTable">删表</button>
      </template>

      <span class="rich-editor__sep" aria-hidden="true" />

      <button
        type="button"
        class="rich-editor__btn"
        :disabled="!canUndo"
        title="撤销 (Ctrl+Z)"
        @click="undo()"
      >
        撤销
      </button>
      <button
        type="button"
        class="rich-editor__btn"
        :disabled="!canRedo"
        title="重做 (Ctrl+Shift+Z)"
        @click="redo()"
      >
        重做
      </button>
    </div>

    <div
      class="rich-editor__body"
      :style="{ '--editor-min-h': `${minHeight}px` }"
    >
      <EditorContent :editor="editor" class="rich-editor__content" />
      <!-- 占位提示：不用 Placeholder 扩展（见脚本顶部注释），
           靠 isEmpty 自己控制显隐。绝对定位不占布局，点一下就聚焦 -->
      <div
        v-if="isEmpty && placeholder"
        class="rich-editor__placeholder"
        aria-hidden="true"
        @click="focusEnd"
      >
        {{ placeholder }}
      </div>
    </div>
  </div>
</template>

<style scoped>
.rich-editor {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--rule);
}

.rich-editor__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-1);
  padding: var(--sp-2) 0;
  border-bottom: 1px solid var(--rule);
}

.rich-editor__btn {
  height: 26px;
  min-width: 26px;
  padding: 0 var(--sp-2);
  border: 1px solid transparent;
  border-radius: var(--r-1);
  background: transparent;
  color: var(--ink-600);
  font-family: var(--ff-sans);
  font-size: var(--fs-label);
  line-height: 1;
  cursor: pointer;
}

.rich-editor__btn:hover:not(:disabled) {
  background: var(--hover-wash);
  color: var(--ink-900);
}

.rich-editor__btn.is-active {
  border-color: var(--rule);
  background: var(--paper-2);
  color: var(--ink-900);
}

.rich-editor__btn:disabled {
  color: var(--ink-400);
  cursor: default;
  opacity: 0.5;
}

.rich-editor__btn--block {
  font-family: var(--ff-serif);
}

.rich-editor__sep {
  width: 1px;
  height: 14px;
  margin: 0 var(--sp-1);
  background: var(--rule);
}

.rich-editor__body {
  position: relative;
  flex: 1;
  min-height: var(--editor-min-h);
  padding-top: var(--sp-4);
}

.rich-editor__placeholder {
  position: absolute;
  top: var(--sp-4);
  left: 0;
  padding: 0 var(--sp-2);
  color: var(--ink-400);
  font-family: var(--ff-serif);
  font-size: var(--fs-body);
  line-height: var(--lh-serif);
  cursor: text;
  pointer-events: auto;
}

/* ## 为什么要用 :deep
   ProseMirror 的编辑区 DOM 由 Tiptap 在运行时创建，不带 scoped 的
   `[data-v-*]` 属性 —— 不加 :deep 一条规则都命中不了。 */
.rich-editor__content :deep(.rich-editor__surface) {
  /* 用变量而不是 `min-height: inherit`：中间多了 `.rich-editor__content` 一层，
     inherit 只能拿到那一层（它自己没有 min-height），链断了就静默变成 0 */
  min-height: var(--editor-min-h);
  padding: 0 var(--sp-2);
  outline: none;
  color: var(--ink-900);
  font-family: var(--ff-serif);
  font-size: var(--fs-body);
  line-height: var(--lh-serif);
}

.rich-editor__content :deep(.rich-editor__surface p) {
  margin: 0 0 var(--sp-3);
  text-indent: 2em;
}

.rich-editor__content :deep(.rich-editor__surface h1) {
  margin: var(--sp-5) 0 var(--sp-3);
  font-family: var(--ff-serif);
  font-size: var(--fs-title);
  font-weight: var(--fw-bold);
  line-height: var(--lh-tight);
  text-indent: 0;
}

.rich-editor__content :deep(.rich-editor__surface h2) {
  margin: var(--sp-4) 0 var(--sp-2);
  font-family: var(--ff-serif);
  font-size: var(--fs-body);
  font-weight: var(--fw-bold);
  line-height: var(--lh-tight);
  text-indent: 0;
}

.rich-editor__content :deep(.rich-editor__surface h3) {
  margin: var(--sp-3) 0 var(--sp-2);
  font-family: var(--ff-serif);
  font-size: var(--fs-label);
  font-weight: var(--fw-bold);
  line-height: var(--lh-tight);
  text-indent: 0;
}

.rich-editor__content :deep(.rich-editor__surface ul),
.rich-editor__content :deep(.rich-editor__surface ol) {
  margin: 0 0 var(--sp-3);
  padding-left: var(--sp-6);
}

.rich-editor__content :deep(.rich-editor__surface li) {
  margin-bottom: var(--sp-1);
}

.rich-editor__content :deep(.rich-editor__surface li p) {
  margin: 0;
  text-indent: 0;
}

.rich-editor__content :deep(.rich-editor__surface blockquote) {
  margin: 0 0 var(--sp-3);
  padding-left: var(--sp-3);
  border-left: 2px solid var(--rule);
  color: var(--ink-600);
}

.rich-editor__content :deep(.rich-editor__surface blockquote p) {
  text-indent: 0;
}

/* 表格（B4-16a）：论文表格是「三线表」形态 —— 上下粗线 + 表头下细线，中间无竖线。
   这是中文学术排版的标准，而 ECharts / EP 的默认全框线会显得像 Excel 截图。 */
.rich-editor__content :deep(.rich-editor__surface table) {
  width: 100%;
  margin: var(--sp-3) 0;
  border-collapse: collapse;
  font-family: var(--ff-serif);
  font-size: var(--fs-body);
  /* ProseMirror 在空单元格里放一个 <br>，不设下限时行高会塌成一条线 */
  table-layout: fixed;
}

.rich-editor__content :deep(.rich-editor__surface th),
.rich-editor__content :deep(.rich-editor__surface td) {
  min-width: 3em;
  padding: var(--sp-1) var(--sp-2);
  border: 1px solid var(--rule);
  text-align: left;
  vertical-align: top;
  /* 单元格里的段落不要首行缩进，也不要段间距 */
  text-indent: 0;
}

.rich-editor__content :deep(.rich-editor__surface th) {
  border-bottom: 1px solid var(--ink-900);
  font-weight: var(--fw-bold);
  background: var(--paper-1);
}

.rich-editor__content :deep(.rich-editor__surface th p),
.rich-editor__content :deep(.rich-editor__surface td p) {
  margin: 0;
  text-indent: 0;
}

/* 选中整格时 ProseMirror 会给 td/th 加 .selectedCell */
.rich-editor__content :deep(.rich-editor__surface .selectedCell) {
  background: var(--mark-blue);
}

/* 插图（B4-16a）：独占一段、居中、不缩进 */
.rich-editor__content :deep(.rich-editor__surface img) {
  display: block;
  max-width: 100%;
  height: auto;
  margin: var(--sp-2) auto;
}

/* 图注：紧跟图片的下一段。用「图片后第一个 p」定位，而不是给图注加 class ——
   class 会被 DOMPurify 剥掉（白名单不放 class），存进去就丢。 */
.rich-editor__content :deep(.rich-editor__surface p:has(> img) + p) {
  margin-top: 0;
  color: var(--ink-600);
  font-size: var(--fs-label);
  text-align: center;
  text-indent: 0;
}

/* 只读态（参考文献章）：去掉工具栏、光标不变文本，也不给 focus 边框 */
.rich-editor.is-readonly .rich-editor__content :deep(.rich-editor__surface) {
  caret-color: transparent;
}

/* ---------- 引用标记（A1） ----------
   **用属性选择器，不用 class**：`sanitizeHtml` 的 `FORBID_ATTR` 里有 `class`，
   存进数据库再读回来时 class 就没了。写 `.cite-ref` 会得到「本地看着有样式、
   刷新后全丢」，而且不报错。

   颜色全部复用已有的 `--mark-*`（B3-14 的标注色系），不新增色值 ——
   `verify:color` 阈值是 0，新写 hex 会让闸门红。 */
.rich-editor__content :deep(.rich-editor__surface span[data-cite-id]) {
  /* 引用是一处「标记」，不是链接：给一点点底色让人看出可点，
     但不做下划线 —— 论文正文里满地蓝色下划线会盖过原文的重点。 */
  background: var(--mark-blue);
  border-radius: 3px;
  padding: 0 2px;
  cursor: pointer;
  /* 换行时不要把 `[12]` 从中间断开 */
  white-space: nowrap;
  transition: background 120ms ease;
}

.rich-editor__content :deep(.rich-editor__surface span[data-cite-id]:hover) {
  background: var(--mark-blue-ink);
}

/* 未解析：黄底 + 虚线，明确「这条有问题」，而不是默默显示成正常引用。
   用黄色而不是红/灰：红是 `--seal`（全站 ≤3 处的强调色），灰太淡打印出来看不见。 */
.rich-editor__content :deep(.rich-editor__surface span[data-cite-unresolved="1"]) {
  background: var(--mark-yellow);
  border-bottom: 1px dashed var(--mark-yellow-ink);
}

/* ---------------- 交叉引用（A5） ----------------

   与引用标记（`data-cite-id`）**必须长得不一样**。

   两者都指向「本文里的另一处」，但性质不同：
   - 引用指向**库里的另一篇文献**，读者要跳出去看；
   - 交叉引用指向**本文的另一页**，读者翻回去看。

   如果颜色一样，用户扫一眼正文分不清「这要去查参考文献」还是「这个在本文里」。
   所以引用用蓝底（`--mark-blue`），交叉引用用**无底色 + 点线**：
   它更像「页码」而不是「链接」。

   同样不能写 class（`sanitizeHtml` 会剥掉），只能用属性选择器。 */
.rich-editor__content :deep(.rich-editor__surface span[data-xref-id]) {
  padding: 0 1px;
  border-bottom: 1px dotted var(--ink-400);
  color: var(--ink-900);
  cursor: pointer;
  white-space: nowrap;
  transition: border-bottom-color 120ms ease;
}

.rich-editor__content :deep(.rich-editor__surface span[data-xref-id]:hover) {
  border-bottom-color: var(--ink-900);
}

/* 目标不见了：与引用同一套黄底提醒，用户学一次就够 */
.rich-editor__content :deep(.rich-editor__surface span[data-xref-unresolved="1"]) {
  background: var(--mark-yellow);
  border-bottom: 1px dashed var(--mark-yellow-ink);
}

/* ---- W2-2（2026-12-20）：正文查找命中（decoration，仅视图层） ----
   普通命中用 `--ux-hit-bg`（黄）；当前那条更深 + 描边（与阅读器 M1-6 同一套变量）。
   这些 class 是 Decoration.inline 加的，不进文档 HTML，所以不会被 sanitize 剥掉。 */
.rich-editor__content :deep(.rich-editor__hit) {
  padding: 0 1px;
  border-radius: var(--ux-r-2);
  background: var(--ux-hit-bg);
  color: inherit;
}

.rich-editor__content :deep(.rich-editor__hit--current) {
  background: var(--ux-hit-current-bg);
  outline: 1px solid var(--ux-hit-current-line);
  color: var(--ux-text-1);
}
</style>
