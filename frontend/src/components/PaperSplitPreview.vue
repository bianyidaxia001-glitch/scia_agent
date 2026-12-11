<script setup lang="ts">
/**
 * 预览分屏（B4-10）：右栏按**模板版式**渲染整篇，跟随编辑区实时变化。
 *
 * ## 与「整篇预览」（PaperPreview）的分工
 *
 * | | 整篇预览（既有） | 预览分屏（本组件） |
 * |---|---|---|
 * | 形态 | 全屏弹窗 | 同页右栏，可拖宽 |
 * | 内容 | 只读已保存的章节 | **当前章取编辑区（含未保存改动）** |
 * | 版式 | 固定的阅读排版 | 按所选模板（页边距 / 字号 / 行距 / 缩进） |
 * | 用途 | 打印 / 存 PDF 前通读 | 边改边看「排出来是什么样」 |
 *
 * 两者不合并：整篇预览要一份「干净的全篇」用于打印，分屏要「随时跟着我改」。
 * 合起来做会导致打印时把未保存的草稿打出去，或者分屏不跟手。
 *
 * ## 为什么用 `zoom` 而不是把 mm 直接换算成 px
 *
 * 模板版心 155–170mm，按 96dpi 是 586–642px。而右栏通常只有 400–500px。
 * 若把元素宽度硬设成 642px，要么横向溢出、要么被压窄（行距与字号比例就失真了）。
 *
 * `zoom` 让**整个版心等比缩小**：字距、行距、页边距的相对关系全保留，
 * 只是整体变小 —— 这才是「看排版」需要的效果。而且 `zoom` 会参与布局计算，
 * 不像 `transform: scale` 那样留下原尺寸的空白。
 *
 * ## 为什么版心宽度以「模板 mm」为基准而不是跟栏宽
 *
 * 版心是**物理量**（170mm 就是 170mm）。跟栏宽走的话，把分屏拖宽会让
 * 每行字数变多、预览与打印结果不一致 —— 那这个预览就没有参考价值了。
 */
import { computed, onMounted, ref, watch } from "vue";

import type { PaperDraft, PaperSection, PaperTemplate } from "@/types/research";
import { renderSectionHtml } from "@/utils/paperRender";
import { isRichHtml, toPlainText } from "@/utils/richText";
import { ensureMathReady, mathReady, renderSectionMath } from "@/utils/paperMath";

const props = defineProps<{
  draft: PaperDraft | null;
  sections: PaperSection[];
  /** 当前选中的章节 id */
  activeSectionId: string;
  /** 编辑区内容（当前章，可能含未保存改动）；可能是 HTML 也可能是纯文本 */
  editorContent: string;
  /** 版式模板；null 时按内置兜底（深色不显示版式细节） */
  template: PaperTemplate | null;
}>();

const emit = defineEmits<{
  (e: "close"): void;
}>();

/** 右栏宽度（px）。拖动分隔条改它，存 localStorage 记住用户偏好。 */
const WIDTH_KEY = "scia_paper_split_width";
const MIN_WIDTH = 280;
const MAX_WIDTH = 880;

function initialWidth(): number {
  try {
    const raw = window.localStorage.getItem(WIDTH_KEY);
    const value = raw === null ? NaN : Number(raw);
    if (Number.isFinite(value) && value >= MIN_WIDTH && value <= MAX_WIDTH) return value;
  } catch {
    /* localStorage 不可用（隐私模式）→ 用默认值 */
  }
  return 460;
}

const width = ref(initialWidth());
const dragging = ref(false);

/**
 * 模板参数 → CSS 变量。
 *
 * ## 为什么 mm 要按 96dpi 换算
 *
 * CSS 的 px 在浏览器里就是 1/96 英寸（CSS 规范定义）。`1mm = 96 / 25.4 px`。
 * 用别的换算（比如 3.78）会让 170mm 版心算成 642px 还是 634px —— 差 8px
 * 在小屏上看得见。
 *
 * 字号用 pt → px：`1pt = 96 / 72 px`。
 */
const pageStyle = computed<Record<string, string>>(() => {
  const tpl = props.template;
  const mmToPx = (mm: number): number => (mm / 25.4) * 96;
  const ptToPx = (pt: number): number => (pt / 72) * 96;

  if (tpl === null) {
    // 兜底：拿不到模板时用一组中性值，至少能读
    return {
      "--page-width": "642px",
      "--page-pad-x": "76px",
      "--page-pad-y": "94px",
      "--body-size": "14px",
      "--body-leading": "1.7",
      "--body-indent": "2em",
      "--title-size": "24px",
      "--heading-size": "18px",
      "--heading-gap": "12px",
    };
  }

  return {
    "--page-width": `${mmToPx(tpl.content_width_mm).toFixed(1)}px`,
    "--page-pad-x": `${mmToPx((tpl.margin_left_mm + tpl.margin_right_mm) / 2).toFixed(1)}px`,
    "--page-pad-y": `${mmToPx((tpl.margin_top_mm + tpl.margin_bottom_mm) / 2).toFixed(1)}px`,
    "--body-size": `${ptToPx(tpl.body_size_pt).toFixed(2)}px`,
    "--body-leading": String(tpl.line_spacing),
    // 首行缩进：「2 字符」= 2 × 字号。用 em 天然满足，且不随换算误差漂移
    "--body-indent": tpl.first_line_indent_chars > 0 ? `${tpl.first_line_indent_chars}em` : "0",
    "--title-size": `${ptToPx(tpl.title_size_pt).toFixed(1)}px`,
    "--heading-size": `${ptToPx(tpl.heading_size_pt).toFixed(1)}px`,
    "--heading-gap": `${ptToPx(tpl.heading_space_before_pt).toFixed(1)}px`,
  };
});

/**
 * 缩放比：让版心完整放进展位。
 *
 * ## 为什么留 32px 余量而不是贴边
 *
 * 预览容器自己有左右内边距，且纵向滚动条会吃掉约 15px。
 * 贴边算会让版心右缘压在滚动条上 —— 而 `zoom` 缩小后视觉上「刚好到边」，
 * 用户很难判断是被裁了还是本来就这样。
 */
const zoom = computed<number>(() => {
  const tpl = props.template;
  const mmToPx = (mm: number): number => (mm / 25.4) * 96;
  const pageWidth = tpl === null ? 642 : mmToPx(tpl.content_width_mm) + mmToPx(tpl.margin_left_mm) + mmToPx(tpl.margin_right_mm);
  const available = Math.max(MIN_WIDTH, width.value) - 32;
  // 上限 1：放大到 100% 就够，再放大会让用户以为「打印出来就这么大」
  return Math.min(1, Math.max(0.45, available / pageWidth));
});

/**
 * 渲染用的章节列表。
 *
 * ## 当前章必须用 `editorContent` 而不是 `section.content`
 *
 * 这是「实时跟随」的全部实现。用后者的话，用户改一个字要按保存才更新预览
 * —— 而重点是「改完立刻看到行数怎么变」。
 *
 * 非当前章仍用已保存内容：它们没有「正在编辑的副本」。
 */
interface RenderSection {
  id: string;
  title: string;
  html: string;
  isActive: boolean;
  isEmpty: boolean;
}

const rendered = computed<RenderSection[]>(() => {
  // 公式编号**全篇连续**（图号也是）：先按章序把起始号发下去，逐章累加。
  // 编号不写进正文，只在渲染时算 —— 在中间插一个公式不必手工改后面的号。
  // 读 `mathReady` 是**有意的**：KaTeX 是动态加载的，加载完成后这个
  // computed 会自己重算，公式从源码变成排版结果，不需要手动刷新。
  void mathReady.value;
  let mathCursor = 1;

  return [...props.sections]
    .sort((a, b) => a.order_index - b.order_index || a.title.localeCompare(b.title))
    .map((section) => {
      const isActive = section.id === props.activeSectionId;
      const raw = isActive ? props.editorContent : section.content;
      const isRefs = section.section_kind === "references";
      // **所有正文都过 sanitize**（见 utils/paperRender 的注释）
      //
      // B4-11 之后正文有两种形态（老稿纯文本 / 新稿富文本 HTML），同一个
      // 编辑器里也可能前脚还是纯文本、保存一次就变 HTML。所以形态由
      // `isRichHtml` 逐段判定，**不能**由「这是当前章吗」来推 ——
      // 当前章也可能是还没被 Tiptap 改写过的纯文本。
      const safe = renderSectionHtml(raw, {
        perLine: isRefs,
        treatAsHtml: isRichHtml(raw),
      });
      // ⚠️ 公式必须在**消毒之后**渲：KaTeX 的输出靠 `class` 排版，
      // 而白名单不放 `class`，先渲后消毒会把它们剥光（详见 utils/paperMath）
      const withMath = isRefs
        ? { html: safe, count: 0 } // 参考文献里不渲公式：GB/T 7714 条目里的 $ 是字符
        : renderSectionMath(safe, mathCursor);
      mathCursor += withMath.count;
      return {
        id: section.id,
        title: section.title,
        html: withMath.html,
        isActive,
        isEmpty: toPlainText(raw).trim() === "",
      };
    });
});

// 分屏打开时才加载 KaTeX（约 280KB）。加载完 `mathReady` 翻真，上面的
// computed 自动重算 —— 首屏不会因为「可能要看公式」而多等一个 chunk
onMounted(() => {
  void ensureMathReady();
});

/** 正文字数（不含参考文献，与侧栏口径一致），让用户看到「排出来多长」。
 *
 *  必须走 `toPlainText`：富文本的 `.length` 把 `<p>`、`<strong>` 这些标签
 *  也算进去了，一章能凭空多出上百字，用户会以为字数统计坏了。 */
const bodyChars = computed(() =>
  [...props.sections]
    .filter((s) => s.section_kind !== "references")
    .reduce((sum, s) => {
      const raw = s.id === props.activeSectionId ? props.editorContent : s.content;
      return sum + toPlainText(raw).trim().length;
    }, 0),
);

const templateLabel = computed(() => props.template?.label ?? "默认版式");

/* ---------------- 拖动改宽 ---------------- */

/**
 * 拖动分隔条。
 *
 * ## 为什么用 document 上的监听而不是 `setPointerCapture`
 *
 * 拖动时鼠标会跑出那条 6px 宽的分隔条（用户不会精准地沿着它移动）。
 * 监听挂在分隔条上时，鼠标一离开就收不到 mousemove，表现为「拖两下就断」。
 * 所以按下时挂到 `document`，松手时摘掉 —— 这是拖拽类交互的通用做法。
 *
 * ## 为什么拖动期间给 body 加类
 *
 * 鼠标划过 iframe / 文本区会切换成 I 形光标，拖动过程中光标忽变很廉价。
 * 加一个类把全局 cursor 锁成 col-resize，并禁止选中文本。
 */
function onDragStart(event: MouseEvent): void {
  event.preventDefault();
  dragging.value = true;
  document.body.classList.add("is-resizing-split");
  const startX = event.clientX;
  const startWidth = width.value;

  const onMove = (moveEvent: MouseEvent): void => {
    // 往左拖 = 右栏变宽，所以是 startX - clientX
    const next = startWidth + (startX - moveEvent.clientX);
    width.value = Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(next)));
  };
  const onUp = (): void => {
    dragging.value = false;
    document.body.classList.remove("is-resizing-split");
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
    try {
      window.localStorage.setItem(WIDTH_KEY, String(width.value));
    } catch {
      /* 隐私模式下写不进去，不影响本次使用 */
    }
  };
  document.addEventListener("mousemove", onMove);
  document.addEventListener("mouseup", onUp);
}

/** 键盘调整：分隔条可聚焦，左右方向键各移动 24px（无障碍要求）。 */
function onKeyResize(event: KeyboardEvent): void {
  const step = event.shiftKey ? 80 : 24;
  let next = width.value;
  if (event.key === "ArrowLeft") next += step;
  else if (event.key === "ArrowRight") next -= step;
  else if (event.key === "Home") next = MAX_WIDTH;
  else if (event.key === "End") next = MIN_WIDTH;
  else return;
  event.preventDefault();
  width.value = Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, next));
  try {
    window.localStorage.setItem(WIDTH_KEY, String(width.value));
  } catch {
    /* 忽略 */
  }
}

/* 宽度变了要重新算 zoom —— `zoom` 是 computed 依赖 width，自动跟随。
   这里只处理「用户把分屏拖到很窄时，版心最小 45% 也放不下」的情况：
   不加额外处理，让横向滚动条出现（总比裁掉右边强）。 */
watch(width, (value) => {
  if (value < MIN_WIDTH) width.value = MIN_WIDTH;
});
</script>

<template>
  <aside class="paper-split" :style="{ width: `${width}px` }" aria-label="预览分屏">
    <!-- 分隔条：可拖动、可聚焦、方向键可调 -->
    <div
      class="paper-split__grip"
      role="separator"
      aria-orientation="vertical"
      :aria-valuenow="width"
      :aria-valuemin="MIN_WIDTH"
      :aria-valuemax="MAX_WIDTH"
      :aria-label="`预览宽度 ${width} 像素，用左右方向键调整`"
      tabindex="0"
      :class="{ 'is-dragging': dragging }"
      @mousedown="onDragStart"
      @keydown="onKeyResize"
    >
      <span class="paper-split__grip-line" aria-hidden="true" />
    </div>

    <div class="paper-split__inner">
      <header class="paper-split__bar">
        <span class="paper-split__label">
          预览 · {{ templateLabel }}
          <span class="paper-split__chars">正文 {{ bodyChars }} 字</span>
        </span>
        <button type="button" class="paper-split__close" aria-label="关闭预览分屏" @click="emit('close')">
          收起
        </button>
      </header>

      <!-- 版式说明：预览是「近似」，不能让用户以为这就是打印结果 -->
      <p class="paper-split__note">
        按所选模板等比缩小显示，用于看段落与行距；最终以导出的 Word 为准
      </p>

      <div class="paper-split__scroll">
        <article class="paper-split__page" :style="{ ...pageStyle, zoom: String(zoom) }">
          <h1 class="paper-split__title">{{ draft?.title ?? "未命名论文" }}</h1>

          <section
            v-for="section in rendered"
            :key="section.id"
            class="paper-split__section"
            :class="{ 'is-active': section.isActive }"
          >
            <h2 class="paper-split__heading">{{ section.title }}</h2>
            <p v-if="section.isEmpty" class="paper-split__empty">（本章暂无内容）</p>
            <!-- eslint-disable-next-line vue/no-v-html -- 内容已在 rendered 里过 DOMPurify，见 utils/paperRender.ts -->
            <div v-else class="paper-split__body" v-html="section.html" />
          </section>
        </article>
      </div>
    </div>
  </aside>
</template>

<style scoped>
.paper-split {
  position: relative;
  flex: 0 0 auto;
  min-width: 0;
  display: flex;
  /* 与编辑区之间靠分隔条隔开，不再另画边框 —— 两侧都是「纸」，
     画一条竖框会读成「两个窗口」 */
}

/* ---- 分隔条 ---- */
.paper-split__grip {
  flex: 0 0 7px;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: col-resize;
  /* 触摸屏上也要能拖：`touch-action: none` 阻止浏览器把手势当成滚动 */
  touch-action: none;
}

.paper-split__grip-line {
  width: 1px;
  height: 100%;
  background: var(--rule);
  transition: background-color 0.15s ease, width 0.15s ease;
}

.paper-split__grip:hover .paper-split__grip-line,
.paper-split__grip.is-dragging .paper-split__grip-line {
  width: 2px;
  background: var(--scia-primary);
}

/* 键盘聚焦时要看得出来 —— 否则 Tab 到这里完全没反馈 */
.paper-split__grip:focus-visible {
  outline: 1px solid var(--scia-primary);
  outline-offset: -1px;
}

.paper-split__inner {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding-left: 4px;
}

.paper-split__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 0 4px;
  flex: 0 0 auto;
}

.paper-split__label {
  font-size: 11.5px;
  color: var(--scia-text-body);
}

.paper-split__chars {
  margin-left: 8px;
  color: var(--scia-text-muted);
}

.paper-split__close {
  flex: 0 0 auto;
  padding: 0 2px;
  border: 0;
  border-radius: 0;
  background: transparent;
  font-family: inherit;
  font-size: 11px;
  color: var(--scia-text-muted);
  cursor: pointer;
}

.paper-split__close:hover {
  color: var(--scia-primary);
}

.paper-split__note {
  flex: 0 0 auto;
  margin: 0 0 6px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--scia-text-muted);
}

.paper-split__scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  /* 纸感：淡底 + 极浅的边界，让「一页纸」从页面上浮出来 */
  padding: 12px;
  background: var(--scia-surface-subtle);
}

/* ---- 一页纸 ---- */
.paper-split__page {
  /* 版心宽度由模板决定（`--page-width`），不跟栏宽 —— 它是物理量 */
  width: var(--page-width);
  padding: var(--page-pad-y) var(--page-pad-x);
  background: var(--paper-card);
  /* 预览是「纸」，给一点点阴影是唯一能表达「浮在桌面上」的方式；
     这是 v2 里少数允许用阴影的地方（其余区块靠墨线分组） */
  box-shadow: 0 1px 3px rgb(0 0 0 / 6%);
  /* zoom 之后宽度可能超出栏宽，允许横向滚动而不是裁切 */
  margin: 0 auto;
}

.paper-split__title {
  margin: 0 0 1.2em;
  font-family: var(--ff-serif);
  font-size: var(--title-size);
  font-weight: 600;
  line-height: 1.4;
  text-align: center;
  color: var(--ink-900);
}

.paper-split__section {
  margin-bottom: 1.4em;
}

/* 当前章左侧标一道细线：分屏最常问「我现在在改哪一章」。
   不用底色 —— 底色会与「选中」的其他语义混。 */
.paper-split__section.is-active {
  border-left: 2px solid var(--mark-blue);
  padding-left: 0.6em;
  margin-left: -0.6em;
}

.paper-split__heading {
  margin: var(--heading-gap) 0 0.5em;
  font-family: var(--ff-serif);
  font-size: var(--heading-size);
  font-weight: 600;
  line-height: 1.5;
  color: var(--ink-900);
}

.paper-split__empty {
  margin: 0;
  font-size: 11.5px;
  font-style: italic;
  color: var(--scia-text-disabled);
}

/* ---- 正文 ----
 *
 * 用 `:deep()` 而不是给 v-html 的内容加 scoped 属性：
 * v-html 注入的节点没有 `data-v-xxx`，scoped 选择器够不到它们。 */
.paper-split__body :deep(p) {
  margin: 0 0 0.4em;
  font-size: var(--body-size);
  line-height: var(--body-leading);
  text-indent: var(--body-indent);
  /* 两端对齐：与 Word 的中文排版一致，右边整齐 */
  text-align: justify;
  color: var(--ink-600);
  overflow-wrap: anywhere;
}

/* ---- 公式（B4-16b）----
 *
 * 这一段样式必须放在预览里而不是 `paperMath.ts`：类名是我们自己加的
 * （`paper-math*`），但**位置由预览决定** —— 同一份 HTML 在导出、
 * 阅读模式里的排法不同，样式跟着宿主走。
 *
 * KaTeX 自己的 `.katex` 样式来自 `katex/dist/katex.min.css`（已全局引入），
 * 这里只管「装公式的那个盒子」。 */
.paper-split__body :deep(.paper-math) {
  /* 行内公式：跟文字齐基线，不能被行高裁掉（KaTeX 上下标会略微超出） */
  display: inline-block;
  max-width: 100%;
  font-size: 1em;
}

.paper-split__body :deep(.paper-math--display) {
  display: block;
  margin: 0.4em 0;
  text-align: center;
}

/* 独立公式：整段一个公式 + 右侧编号。用 flex 把「居中」与「右对齐编号」
 * 分开做 —— 写成 `text-align: center` 再给编号 `float: right` 的话，
 * 长公式会把编号挤到下一行（float 不参与父元素宽度计算）。 */
.paper-split__body :deep(.paper-math--block) {
  display: flex;
  align-items: center;
  gap: 0.5em;
  margin: 0.5em 0;
  /* 独立公式不缩进：首行缩进会让公式相对编号整体右移，看起来像没居中 */
  text-indent: 0;
}

.paper-split__body :deep(.paper-math--block .paper-math__body) {
  /* `flex: 1` + 内部居中：编号占固定宽度后，公式在**剩余空间**里居中。
   * 若用 `justify-content: center` 把两者一起居中，编号会贴在公式右边、
   * 而不是页面的右边缘 —— 而期刊要求的是后者。 */
  flex: 1;
  min-width: 0;
  text-align: center;
  overflow-x: auto;
}

.paper-split__body :deep(.paper-math__num) {
  flex: 0 0 auto;
  font-family: var(--ff-serif);
  font-size: var(--body-size);
  color: var(--ink-600);
  /* 编号不参与两端对齐的字距拉伸 */
  font-variant-numeric: tabular-nums;
}

/* 公式写错时 KaTeX 输出 `.katex-error`（默认内联红色）。
 * 这里只补一个「等宽 + 可换行」：超长错误消息会把版心撑破。 */
.paper-split__body :deep(.katex-error) {
  overflow-wrap: anywhere;
  font-family: var(--ff-mono, monospace);
}

/* ---------------- 交叉引用（A5） ----------------

   预览里要看起来像「纸上的一个号」，而不是链接：
   **不加底纹、不加下划线、不加颜色** —— 打印出来就是「图 3」这几个字，
   与 Word 里交叉引用的呈现一致。

   屏幕上看不出它可点是个可接受的代价：预览本来就不主推交互
   （点击跳转做在编辑区，那里才是用户改稿的地方）。
   给一点点虚线只为让人别把它误当成手打的错字。 */
.paper-split__body :deep(span[data-xref-id]) {
  border-bottom: 1px dotted var(--rule, currentColor);
  cursor: pointer;
}

/* 目标不见了：黄底提醒。这一条**故意在预览里也显眼** ——
   打印前不发现「图 ?」，投出去就是审稿人挑。 */
.paper-split__body :deep(span[data-xref-unresolved="1"]) {
  background: var(--mark-yellow, transparent);
}

/* 表格与列表不缩进（首行缩进会让表格右移、列表符号错位） */
.paper-split__body :deep(table),
.paper-split__body :deep(ul),
.paper-split__body :deep(ol) {
  text-indent: 0;
  margin: 0.6em 0;
}

.paper-split__body :deep(table) {
  width: 100%;
  border-collapse: collapse;
  font-size: calc(var(--body-size) * 0.95);
}

.paper-split__body :deep(th),
.paper-split__body :deep(td) {
  border: 1px solid var(--rule);
  padding: 3px 6px;
  text-align: left;
}

.paper-split__body :deep(ul),
.paper-split__body :deep(ol) {
  padding-left: 1.6em;
}

.paper-split__body :deep(li) {
  font-size: var(--body-size);
  line-height: var(--body-leading);
}
</style>

<!-- 拖动期间要锁全局光标：scoped 样式作用不到 body -->
<style>
body.is-resizing-split {
  cursor: col-resize;
  user-select: none;
}
</style>
