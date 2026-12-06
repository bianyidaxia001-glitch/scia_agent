/**
 * 科研绘图的标注层（2026-11-22 从 `FigureView.vue` 拆出）。
 *
 * 一层透明 canvas 盖在图表上，支持文字 / 箭头 / 方框，坐标归一化到 0—1
 * （见 `utils/annotation.ts`），所以预览和 3600px 导出视觉比例一致。
 *
 * ## 为什么这一块最适合抽出来
 *
 * 它是全文件里**耦合最低**的一段：量尺寸走 `canvas.parentElement`，
 * 不依赖 stageSize / option / 数据表；坐标全归一化，不依赖像素。
 * 唯一的外部输入是「纸张尺寸变了要重设 canvas 分辨率」。
 *
 * ## 搬移方式
 *
 * 函数体逐行复制，一行没改。状态用同名变量定义在 composable 内，
 * 模板里的 `annCanvasRef` / `annTool` 等写法不用动 —— 解构出来即是同一批 Ref。
 *
 * ## 留在父组件的 `onGlobalKeydown`
 *
 * 那个函数处理的是 **Ctrl+Z / Ctrl+Y 撤销重做**（图编辑历史），
 * 与标注无关，所以没搬过来。标注自己的 Delete 键在 `onAnnKeydown` 里，
 * 绑在标注工具条上（`@keydown`），不影响全局。
 */
import { ElMessage } from "element-plus";
import { nextTick, ref, watch, type ComputedRef } from "vue";

import {
  ANNOTATION_COLORS,
  drawAnnotations,
  nextAnnotationId,
  type Annotation,
  type AnnotationKind,
} from "@/utils/annotation";

/**
 * @param paperBox 画布尺寸（同步 canvas 分辨率用）
 * @param onCommit 可选：每次「标注集合真的变了」时回调一次（B5-16 接撤销栈用）
 *
 * ## 为什么用回调而不是 watch(annotations)
 *
 * 撤销/重做会**整份替换** `annotations`（`applySnapshot`），watch 分不清
 * 「用户画了一条」与「撤销把三条换回两条」—— 后者若也提交，历史会被
 * 撤销动作自己刷满，用户按 Ctrl+Z 会看到图在抖。
 * 回调只在用户操作处调用，语义明确。
 */
export function useAnnotations(
  paperBox: ComputedRef<{ w: number; h: number }>,
  onCommit?: () => void,
  /**
   * 初始标注色（B5-18）。
   *
   * 原来是写死的 `ANNOTATION_COLORS[0].value`（`utils/annotation.ts` 那份
   * 写死 5 色的第一色）。但图上的标注色现在由**绘图主题**决定
   * （`THEMES[i].annotation`），两套色板不同步时，用户开局拿到的颜色可能
   * 根本不在当前主题里 —— 表现为「没有色块被高亮，但画出来是红的」。
   *
   * 缺省仍回落到老常量：这个 composable 只有一个调用点（`FigureView`），
   * 但保留缺省比强制传更稳 —— 将来若有别处复用（比如示意画板），不传也能工作。
   */
  options: { initialColor?: string } = {},
) {
  const annotations = ref<Annotation[]>([]);
  /** 当前工具。pointer 表示不画、只用来点选已有标注。 */
  const annTool = ref<AnnotationKind | "pointer">("pointer");
  const annColor = ref<string>(options.initialColor ?? ANNOTATION_COLORS[0].value);
  /** 正在拖的那一条（还没落进 annotations） */
  const annSizing = ref<Annotation | null>(null);
  const selectedAnnId = ref<string | null>(null);
  const annCanvasRef = ref<HTMLCanvasElement | null>(null);
  /** 待输入文字的那条标注（点一下画布就弹出输入框） */
  const annTextInput = ref<{ x: number; y: number; value: string } | null>(null);
  const annTextInputRef = ref<HTMLInputElement | null>(null);

  /* ============================================================
     标注层：绘制与交互
     ============================================================ */

  /** 把 canvas 的 CSS 尺寸同步成它的像素尺寸，否则高 dpi 屏上会糊。 */
  function syncAnnCanvasSize(): void {
    const canvas = annCanvasRef.value;
    const paper = canvas?.parentElement;
    if (canvas === null || canvas === undefined || paper === null || paper === undefined) {
      return;
    }
    const rect = paper.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4) {
      return;
    }
    const dpr = window.devicePixelRatio || 1;
    const w = Math.round(rect.width * dpr);
    const h = Math.round(rect.height * dpr);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    redrawAnnotations();
  }

  /** 重画整层（拖拽中会把 annSizing 一起画上，做出实时预览） */
  function redrawAnnotations(): void {
    const canvas = annCanvasRef.value;
    if (canvas === null) {
      return;
    }
    const ctx = canvas.getContext("2d");
    if (ctx === null) {
      return;
    }
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    const all = annSizing.value === null ? annotations.value : [...annotations.value, annSizing.value];
    if (all.length === 0) {
      return;
    }
    drawAnnotations(ctx, all, canvas.width, canvas.height);

    // 选中态：给选中的那条套一个虚线框（只在屏幕上看，不进导出）
    const picked = annotations.value.find((a) => a.id === selectedAnnId.value);
    if (picked !== undefined) {
      const pad = canvas.width * 0.006;
      ctx.save();
      ctx.strokeStyle = "#1a6fd4";
      ctx.lineWidth = Math.max(1, canvas.width * 0.0015);
      ctx.setLineDash([canvas.width * 0.008, canvas.width * 0.006]);
      if (picked.kind === "text") {
        // 文字没有存尺寸，按字号估一个框
        const fs = canvas.width * (picked.fontSize ?? 0.022);
        const lines = (picked.text ?? "").split("\n");
        const widest = Math.max(...lines.map((l) => l.length), 1) * fs * 0.62;
        ctx.strokeRect(
          picked.x * canvas.width - pad,
          picked.y * canvas.height - pad,
          widest + pad * 2,
          lines.length * fs * 1.32 + pad * 2,
        );
      } else {
        const x = Math.min(picked.x, picked.x + picked.w) * canvas.width;
        const y = Math.min(picked.y, picked.y + picked.h) * canvas.height;
        const w = Math.abs(picked.w) * canvas.width;
        const h = Math.abs(picked.h) * canvas.height;
        ctx.strokeRect(x - pad, y - pad, Math.max(w, 6) + pad * 2, Math.max(h, 6) + pad * 2);
      }
      ctx.restore();
    }
  }

  /** 鼠标位置换成 0—1 归一化坐标 */
  function normPoint(ev: PointerEvent | MouseEvent): { x: number; y: number } | null {
    const canvas = annCanvasRef.value;
    if (canvas === null) {
      return null;
    }
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 1 || rect.height < 1) {
      return null;
    }
    return {
      x: Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width)),
      y: Math.min(1, Math.max(0, (ev.clientY - rect.top) / rect.height)),
    };
  }

  let dragStart: { x: number; y: number } | null = null;

  function onAnnPointerDown(ev: PointerEvent): void {
    const point = normPoint(ev);
    if (point === null) {
      return;
    }

    if (annTool.value === "pointer") {
      // 点选：从上往下找第一个命中的（后画的在上层）
      const hit = [...annotations.value].reverse().find((a) => hits(a, point));
      selectedAnnId.value = hit?.id ?? null;
      redrawAnnotations();
      return;
    }

    if (annTool.value === "text") {
      // 文字：点一下就地弹输入框，不拖
      annTextInput.value = { x: point.x, y: point.y, value: "" };
      selectedAnnId.value = null;
      redrawAnnotations();
      /* 必须用 nextTick 等 Vue 把 input 插进 DOM 再聚焦。
         早先写的是 `Promise.resolve().then(...)` —— 它排在 Vue 的渲染微任务**之前**，
         拿到的是 null，focus 失败后浏览器立刻触发 blur，
         而 blur 绑的是 commitAnnText，文本为空就取消了 —— 表现为
         「点了文字工具、画布上什么都没出现」。 */
      void nextTick(() => annTextInputRef.value?.focus());
      return;
    }

    dragStart = point;
    annSizing.value = {
      id: nextAnnotationId(),
      kind: annTool.value,
      color: annColor.value,
      x: point.x,
      y: point.y,
      w: 0,
      h: 0,
    };
    (ev.target as HTMLElement).setPointerCapture?.(ev.pointerId);
  }

  function onAnnPointerMove(ev: PointerEvent): void {
    if (annSizing.value === null || dragStart === null) {
      return;
    }
    const point = normPoint(ev);
    if (point === null) {
      return;
    }
    annSizing.value = {
      ...annSizing.value,
      w: point.x - dragStart.x,
      h: point.y - dragStart.y,
    };
    redrawAnnotations();
  }

  function onAnnPointerUp(): void {
    const sizing = annSizing.value;
    annSizing.value = null;
    dragStart = null;
    if (sizing === null) {
      return;
    }
    // 拖得太小当误触丢掉（箭头和矩形都一样，2% 以内算没拖）
    if (Math.abs(sizing.w) < 0.02 && Math.abs(sizing.h) < 0.02) {
      redrawAnnotations();
      return;
    }
    annotations.value = [...annotations.value, sizing];
    onCommit?.();
    selectedAnnId.value = sizing.id;
    redrawAnnotations();
  }

  /** 命中判定：给点选和删除用。 */
  function hits(a: Annotation, p: { x: number; y: number }): boolean {
    if (a.kind === "text") {
      const fs = a.fontSize ?? 0.022;
      const lines = (a.text ?? "").split("\n");
      const w = Math.max(...lines.map((l) => l.length), 1) * fs * 0.62;
      const h = lines.length * fs * 1.32;
      // 宽度按比例看，x 是宽的比、y 是高的比，所以用宽做基准换算
      return p.x >= a.x - 0.01 && p.x <= a.x + w + 0.01 && p.y >= a.y - 0.01 && p.y <= a.y + h + 0.01;
    }
    const x1 = Math.min(a.x, a.x + a.w);
    const x2 = Math.max(a.x, a.x + a.w);
    const y1 = Math.min(a.y, a.y + a.h);
    const y2 = Math.max(a.y, a.y + a.h);
    const pad = 0.012;
    return p.x >= x1 - pad && p.x <= x2 + pad && p.y >= y1 - pad && p.y <= y2 + pad;
  }

  function commitAnnText(): void {
    const draft = annTextInput.value;
    if (draft === null) {
      return;
    }
    const text = draft.value.trim();
    annTextInput.value = null;
    if (text === "") {
      return;
    }
    const item: Annotation = {
      id: nextAnnotationId(),
      kind: "text",
      color: annColor.value,
      x: draft.x,
      y: draft.y,
      w: 0,
      h: 0,
      text,
    };
    annotations.value = [...annotations.value, item];
    onCommit?.();
    selectedAnnId.value = item.id;
    redrawAnnotations();
  }

  function cancelAnnText(): void {
    annTextInput.value = null;
  }

  function deleteAnnotation(id: string | null): void {
    if (id === null) {
      return;
    }
    annotations.value = annotations.value.filter((a) => a.id !== id);
    onCommit?.();
    if (selectedAnnId.value === id) {
      selectedAnnId.value = null;
    }
    redrawAnnotations();
  }

  function clearAnnotations(): void {
    if (annotations.value.length === 0) {
      return;
    }
    annotations.value = [];
    selectedAnnId.value = null;
    redrawAnnotations();
    onCommit?.();
    ElMessage.success("标注已清空");
  }

  function onAnnKeydown(ev: KeyboardEvent): void {
    if (ev.key !== "Delete" && ev.key !== "Backspace") {
      return;
    }
    if (selectedAnnId.value === null) {
      return;
    }
    // 正在输入文字时不抢键
    const tag = (ev.target as HTMLElement | null)?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA") {
      return;
    }
    ev.preventDefault();
    deleteAnnotation(selectedAnnId.value);
  }

  watch(annotations, () => redrawAnnotations(), { deep: true });
  watch(annTool, (next) => {
    if (next !== "pointer") {
      selectedAnnId.value = null;
      redrawAnnotations();
    }
  });
  /**
   * 纸张尺寸变化后重设 canvas 分辨率。
   *
   * 必须同时判 `paperBox` 的两个值：早期版本只 watch 了一个，窗口拉大后
   * 标注全部跑偏（canvas 像素尺寸没跟上 CSS 尺寸）。
   * 用 Promise.resolve().then 延到下一拍，等 DOM 尺寸落定再量。
   */
  watch(
    () => [paperBox.value.w, paperBox.value.h],
    () => {
      void Promise.resolve().then(() => syncAnnCanvasSize());
    },
  );

  return {
    annotations,
    annTool,
    annColor,
    annSizing,
    selectedAnnId,
    annCanvasRef,
    annTextInput,
    annTextInputRef,
    syncAnnCanvasSize,
    redrawAnnotations,
    onAnnPointerDown,
    onAnnPointerMove,
    onAnnPointerUp,
    commitAnnText,
    cancelAnnText,
    deleteAnnotation,
    clearAnnotations,
    onAnnKeydown,
  };
}
