<script setup lang="ts">
/**
 * 拼图页（B5-14）：把 N 张子图按网格合成一张，带 `(a)(b)(c)` 标号与统一图注。
 *
 * ## 为什么单独一页而不是绘图页的一个按钮
 *
 * 绘图页是「单张图的编辑态」——数据表、样式、标注、撤销，全部围绕一张图。
 * 拼图的输入是**已经做完的几张图**，中间产物是一张新图，再往下还可能是
 * 「拼图再加进图库」（B5-30）。塞进绘图页会让那个页面的状态再多一层
 * 「我现在编辑的是哪一张」，而它已经有 12 个样式 ref + 撤销栈了。
 *
 * 三栏结构与绘图页一致（列表 / 画布 / 属性），因为用户刚从那页过来，
 * 手上不该换一套肌肉记忆。
 *
 * ## 预览为什么按「最终像素」渲染再缩小显示
 *
 * 若按容器宽度渲染，预览里的字距、换行与成品不一致 —— 用户在预览里看着
 * 图注正好一行，导出后变成两行。所以一律按 `毫米 × dpi` 的真实像素渲染，
 * 再靠 CSS `width: 100%` 缩到容器里：**看到的就是导出的**。
 *
 * 代价是每次重绘要开一张 2103×1400 的 canvas（约 300ms）。所以重绘走防抖，
 * 而 `layout` 的参数变化才触发（拖动窗口大小不触发）。
 */
import { computed, nextTick, ref, watch } from "vue";
import { ElMessage } from "element-plus";

import PageShell from "@/components/PageShell.vue";
import { useCompositeStore } from "@/stores/composite";
import {
  CELL_ASPECTS,
  computeCompositeLayout,
  panelLabel,
  type CompositeLayout,
} from "@/utils/compositeLayout";
import { composeComposite, type CompositePanel } from "@/utils/compositeDraw";
import FigureLibraryPicker from "@/components/figure/FigureLibraryPicker.vue";
import { apiCreateFigure, apiFetchFigureBlob, type LibraryFigure } from "@/api/figures";
import { messageOf } from "@/utils/paperError";
import {
  EXPORT_DPI_OPTIONS,
  EXPORT_PRESETS,
  describeExportSize,
  mmToPx,
  ptToPx,
} from "@/utils/exportSize";

const store = useCompositeStore();

/* ---------------- 布局参数 ---------------- */

/**
 * 列数。默认 2 —— 三张图时 2 列排成「2 + 1」，是导师最常见的排法；
 * 1 列会很高、3 列在双栏宽下每张只有 5.9cm（单栏图都放不下）。
 */
/**
 * 所有排版参数都从 store 的持久化值初始化。
 *
 * ## 为什么不留 `ref(2)` 这种字面量初值
 *
 * 那样「刷新后参数回来」要再写一段「挂载后从 store 赋值」的代码，
 * 而那段只要漏一个字段就变成「这一项刷新后丢」—— 且不会报错。
 * 直接以 store 为初值，漏字段的问题从源头消失。
 */
const columns = ref(store.options.columns);

/** 单元格比例。默认 4:3 —— 多数图（柱状 / 折线）本来就是偏方的。 */
const aspectKey = ref(store.options.aspectKey);
const aspectValue = computed(
  () => CELL_ASPECTS.find((item) => item.key === aspectKey.value)?.value ?? 4 / 3,
);

/** 子图间距（mm）。2mm 在 17.8cm 宽下看起来是「一组图」而不「两张图」。 */
const gapMm = ref(store.options.gapMm);
/** 外边距（mm）。0 是正解：期刊排版时图片外框不该自带白边。 */
const marginMm = ref(store.options.marginMm);

/** 标号字号（pt）。9pt 是 Elsevier 的惯例下限。 */
const labelPt = ref(store.options.labelPt);
/** 图注字号（pt）。与正文 8pt 对齐是多数期刊要求。 */
const captionPt = ref(store.options.captionPt);
/** 标号与图之间的空隙（pt）。 */
const labelGapPt = ref(store.options.labelGapPt);
/** 图注与最后一行之间的空隙（mm）。 */
const captionGapMm = ref(store.options.captionGapMm);

const caption = ref(store.options.caption);

/** 导出宽（mm）/ DPI。默认双栏 17.8cm @ 300dpi —— 投稿最常见。 */
const widthMm = ref(store.options.widthMm);
const dpi = ref(store.options.dpi);

/* ---------------- 预览与合成 ---------------- */

const previewUrl = ref("");
const composing = ref(false);
const composeError = ref("");

/** 目标像素宽度：与 B5-12 同一口径（物理宽 + dpi）。 */
const widthPx = computed(() => {
  const px = mmToPx(widthMm.value, dpi.value);
  return Math.min(Math.max(px, 200), 12000);
});

/**
 * 布局。所有尺寸在这里一次算清，绘制层不再算任何比例。
 *
 * `labelHeightPx` 用「字号 + 空隙」而不是字号本身：标号是基线对齐的，
 * 只留字号高度会让 `(g)` 的下伸部分（g 的尾巴）压到图上。
 */
const layout = computed<CompositeLayout>(() => {
  const labelFontPx = ptToPx(labelPt.value, dpi.value);
  const captionFontPx = ptToPx(captionPt.value, dpi.value);
  const hasCaption = caption.value.trim() !== "";
  return computeCompositeLayout(store.panels.length, {
    widthPx: widthPx.value,
    columns: columns.value,
    cellAspect: aspectValue.value,
    gapPx: mmToPx(gapMm.value, dpi.value),
    marginPx: mmToPx(marginMm.value, dpi.value),
    labelHeightPx: labelFontPx === 0 ? 0 : labelFontPx + ptToPx(labelGapPt.value, dpi.value),
    captionHeightPx: hasCaption
      ? captionFontPx * 1.6 * estimateCaptionLines.value
      : 0,
    captionGapPx: hasCaption ? mmToPx(captionGapMm.value, dpi.value) : 0,
  });
});

/**
 * 图注行数的**估算**（不测字宽）。
 *
 * ## 为什么布局里要用估算而不是实测
 *
 * 实测要 canvas，而 `layout` 是同步 computed —— 在里面开 canvas 会让
 * 「算布局」变成有副作用的操作，还会在 SSR / 首帧拿到 0 宽。
 *
 * 估算的偏差只影响**图注区高度**（多了底部留白、少了截断一行）。
 * 为了不让它截断，估算刻意**偏大**：按「每行字数 × 0.85」算，
 * 宁可多留半行白也不吃掉最后一句话。
 */
const estimateCaptionLines = computed(() => {
  const text = caption.value.trim();
  if (text === "") return 0;
  const fontPx = ptToPx(captionPt.value, dpi.value);
  if (fontPx <= 0) return 1;
  const usable = Math.max(1, widthPx.value - mmToPx(marginMm.value, dpi.value) * 2);
  // 中英混排按「一个汉字 = 1 个字宽、一个西文字符 = 0.55」估
  let unitsPerLine = 0;
  for (const line of text.split(/\r?\n/)) {
    let units = 0;
    for (const ch of line) units += ch.codePointAt(0)! > 0x2e80 ? 1 : 0.55;
    unitsPerLine += Math.ceil(units / (usable / fontPx / 0.85));
  }
  return Math.max(1, unitsPerLine);
});

let redrawTimer: ReturnType<typeof setTimeout> | null = null;

/**
 * 重绘。
 *
 * 防抖 280ms：改一个数字会连发多次 change（滑块、输入框），
 * 每次都跑一张 300 万像素的 canvas 合成会卡到没法调参数。
 */
function scheduleRedraw(): void {
  if (redrawTimer !== null) clearTimeout(redrawTimer);
  redrawTimer = setTimeout(() => {
    redrawTimer = null;
    void redraw();
  }, 280);
}

async function redraw(): Promise<void> {
  if (store.panels.length === 0) {
    previewUrl.value = "";
    composeError.value = "";
    return;
  }
  composing.value = true;
  composeError.value = "";
  try {
    const url = await composeComposite(store.panels, layout.value, {
      caption: caption.value,
      labelFontPx: ptToPx(labelPt.value, dpi.value),
      captionFontPx: ptToPx(captionPt.value, dpi.value),
      captionLineHeight: 1.6,
      background: "#ffffff",
    });
    previewUrl.value = url;
  } catch (error) {
    composeError.value = error instanceof Error ? error.message : "合成失败";
    previewUrl.value = "";
  } finally {
    composing.value = false;
  }
}

/**
 * 参数变化 → 写回 store（跨刷新保留）。
 *
 * 与重绘的 watch 分开写：那个 watch 里有 `store.panels.length` 等**非参数**项，
 * 合并成一个会把「加了张图」也当成「参数变了」去写盘。
 */
watch(
  [columns, aspectKey, gapMm, marginMm, labelPt, captionPt, labelGapPt, captionGapMm, caption, widthMm, dpi],
  () => {
    store.setOptions({
      columns: columns.value,
      aspectKey: aspectKey.value,
      gapMm: gapMm.value,
      marginMm: marginMm.value,
      labelPt: labelPt.value,
      captionPt: captionPt.value,
      labelGapPt: labelGapPt.value,
      captionGapMm: captionGapMm.value,
      caption: caption.value,
      widthMm: widthMm.value,
      dpi: dpi.value,
    });
  },
);

// 影响画面的所有输入都要触发重绘。**不要 watch 整个 layout** ——
// computed 每次求值都是新对象，watch 会永远认为「变了」而无限重绘
watch(
  () => [
    store.panels.length,
    store.panels.map((item) => item.id).join(","),
    columns.value,
    aspectKey.value,
    gapMm.value,
    marginMm.value,
    labelPt.value,
    captionPt.value,
    labelGapPt.value,
    captionGapMm.value,
    caption.value,
    widthMm.value,
    dpi.value,
  ],
  () => scheduleRedraw(),
  { immediate: true },
);

/* ---------------- 加图 ---------------- */

const fileInput = ref<HTMLInputElement | null>(null);

function openFilePicker(): void {
  fileInput.value?.click();
}

/**
 * 本地图片 → dataURL。
 *
 * ## 为什么转 dataURL 而不是留 File / objectURL
 *
 * objectURL 的生命周期挂在 document 上，页面一刷就失效；
 * 而 store 要能持久化（`localStorage` 只存字符串）。转成 dataURL 之后
 * 「内存里的一串」与「存起来的一串」是同一个东西，不存在两边不同步。
 */
function readAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(new Error(`读取「${file.name}」失败`));
    reader.readAsDataURL(file);
  });
}

async function onFilesChosen(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  // 清空 input 的 value：不清的话选同一张图第二次不会触发 change
  input.value = "";
  if (files.length === 0) return;

  let added = 0;
  let duplicated = 0;
  for (const file of files) {
    if (!file.type.startsWith("image/")) {
      ElMessage.warning(`「${file.name}」不是图片，已跳过`);
      continue;
    }
    try {
      const src = await readAsDataUrl(file);
      const ok = store.add({ id: `p-${Date.now().toString(36)}-${added}`, src, name: file.name });
      if (ok) added += 1;
      else duplicated += 1;
    } catch (error) {
      ElMessage.error(error instanceof Error ? error.message : "读取失败");
    }
  }
  if (added > 0) ElMessage.success(`已加入 ${added} 张`);
  if (duplicated > 0) ElMessage.info(`${duplicated} 张与已有子图重复，已跳过`);
}

/* ---------------- 从图库选图（B5-30） ---------------- */

/**
 * 图库选择器。
 *
 * ## 为什么这是 B5-30 的第一个真实调用方
 *
 * 图库如果没有消费方，就是「做了但接不上」——本项目最典型的缺陷。
 * 拼图页天然需要「从已有图里挑几张」，正好把选择器跑通；
 * 之后 B5-27 的 PPT 插图可以直接复用它。
 */
const libraryOpen = ref(false);

/** 已经拼进来的图不再可选 —— 防止选到同一张两次（标号会变成 (a)(a)） */
const inUseIds = ref<string[]>([]);

async function openLibrary(): Promise<void> {
  // 拼图里的子图是从 dataURL 来的，没有图库 id；用「名字包含」判重不可靠。
  // 所以这里只把「本次会话里从图库选进来的」记为已用，其余交给用户自己判断。
  libraryOpen.value = true;
}

/**
 * 把图库里的图加进拼图。
 *
 * 需要先用 `apiFetchFigureBlob` 取字节再转 dataURL —— 图库返回的是
 * 元数据，不含图本身（列表带 base64 会让响应到几 MB）。
 */
async function onLibraryPicked(figures: LibraryFigure[]): Promise<void> {
  let added = 0;
  for (const figure of figures) {
    try {
      const blob = await apiFetchFigureBlob(figure.id);
      const src = await blobToDataUrl(blob);
      const ok = store.add({
        id: `lib-${figure.id}`,
        src,
        name: figure.title,
      });
      if (ok) {
        added += 1;
        inUseIds.value.push(figure.id);
      }
    } catch (error) {
      ElMessage.error(messageOf(error, `读取「${figure.title}」失败`));
    }
  }
  if (added > 0) ElMessage.success(`已从图库加入 ${added} 张`);
  else if (figures.length > 0) ElMessage.info("这几张已经在拼图里了");
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(new Error("读取图片失败"));
    reader.readAsDataURL(blob);
  });
}

/* ---------------- 存入图库（B5-30） ---------------- */

const savingLibrary = ref(false);

/**
 * 把拼好的图存进图库。
 *
 * 用「导出前的合成结果」而不是预览缓存：预览是 280ms 防抖的，
 * 用户改完最后一个字立刻点存，会存下上一版。
 */
async function saveToLibrary(): Promise<void> {
  if (store.panels.length === 0) {
    ElMessage.warning("还没有子图，先加几张");
    return;
  }
  savingLibrary.value = true;
  try {
    const url = await composeComposite(store.panels, layout.value, {
      caption: caption.value,
      labelFontPx: ptToPx(labelPt.value, dpi.value),
      captionFontPx: ptToPx(captionPt.value, dpi.value),
      captionLineHeight: 1.6,
      background: "#ffffff",
    });
    const blob = await (await fetch(url)).blob();
    const figure = await apiCreateFigure(blob, {
      title: (caption.value.trim().slice(0, 30) || "拼图").replace(/\n/g, " "),
      source: "composite",
      width: layout.value.width,
      height: layout.value.height,
      dpi: dpi.value,
    });
    ElMessage.success(`已存入图库：「${figure.title}」`);
  } catch (error) {
    ElMessage.error(messageOf(error, "存入图库失败"));
  } finally {
    savingLibrary.value = false;
  }
}

/* ---------------- 导出 ---------------- */

const exporting = ref(false);

async function exportPng(): Promise<void> {
  if (store.panels.length === 0) {
    ElMessage.warning("还没有子图，先加几张");
    return;
  }
  if (composeError.value !== "") {
    ElMessage.error("当前拼图合成失败，先修好再加导出");
    return;
  }
  exporting.value = true;
  try {
    // 导出前**必定重绘一次**，不用预览缓存：
    // 预览是 280ms 防抖的，用户改完最后一个字立刻点导出会拿到上一版
    const url = await composeComposite(store.panels, layout.value, {
      caption: caption.value,
      labelFontPx: ptToPx(labelPt.value, dpi.value),
      captionFontPx: ptToPx(captionPt.value, dpi.value),
      captionLineHeight: 1.6,
      background: "#ffffff",
    });
    const response = await fetch(url);
    const blob = await response.blob();
    downloadBlob(blob, `拼图_${stamp()}.png`);
    ElMessage.success(`已导出 ${describeExportSize({
      widthPx: layout.value.width,
      heightPx: layout.value.height,
      widthMm: widthMm.value,
      heightMm: Math.round((layout.value.height / dpi.value) * 25.4 * 100) / 100,
      dpi: dpi.value,
    })}`);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : "导出失败");
  } finally {
    exporting.value = false;
  }
}

function stamp(): string {
  const d = new Date();
  const pad = (n: number): string => String(n).padStart(2, "0");
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}`;
}

function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  // 立刻 revoke 会让下载中断（点击还在队列里），延后一拍
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ---------------- 列表操作 ---------------- */

function removePanel(panel: CompositePanel): void {
  store.remove(panel.id);
}

function movePanel(panel: CompositePanel, delta: number): void {
  store.move(panel.id, delta);
}

function clearAll(): void {
  store.clear();
  ElMessage.success("已清空拼图");
}

/** 预览信息条：让用户知道「这张图导出会有多大、几行几列」。 */
const previewHint = computed(() => {
  if (store.panels.length === 0) return "还没有子图";
  const size = {
    widthPx: layout.value.width,
    heightPx: layout.value.height,
    widthMm: widthMm.value,
    heightMm: Math.round((layout.value.height / dpi.value) * 25.4 * 100) / 100,
    dpi: dpi.value,
  };
  return `${layout.value.columns} 列 × ${layout.value.rows} 行 · ${describeExportSize(size)}`;
});

// 首次进入时如果 store 里已有（上次的）子图，等 DOM 就绪后绘一次
void nextTick().then(() => {
  if (store.panels.length > 0) void redraw();
});
</script>

<template>
  <div class="composite-page">
    <PageShell
      title="拼图"
      eyebrow="研究"
      hint="把几张图拼成一张，带 (a)(b)(c) 标号与统一图注"
      flush
    />

    <div class="composite">
      <!-- 左：子图列表 + 加图 -->
      <aside class="composite__panel">
        <div class="composite__panel-head">
          <span class="composite__panel-title">子图</span>
          <span class="composite__count">{{ store.panels.length }}</span>
          <el-button
            v-if="store.panels.length > 0"
            link
            size="small"
            @click="clearAll"
          >
            清空
          </el-button>
        </div>
        <div class="composite__panel-body">
          <div class="composite__add">
            <el-button size="small" @click="openFilePicker">＋ 上传图片</el-button>
            <el-button size="small" @click="openLibrary">从图库选</el-button>
            <input
              ref="fileInput"
              type="file"
              accept="image/*"
              multiple
              class="composite__file"
              @change="onFilesChosen"
            />
          </div>
          <p class="composite__tip">
            也可以到「数据图表」页点「加入拼图」，把当前这张图直接送过来。
          </p>

          <p v-if="!store.persisted && store.persistReason !== ''" class="composite__warn">
            {{ store.persistReason }}
          </p>

          <ul v-if="store.panels.length > 0" class="composite__list">
            <li
              v-for="(panel, index) in store.panels"
              :key="panel.id"
              class="composite__item"
            >
              <span class="composite__label">({{ panelLabel(index) }})</span>
              <img class="composite__thumb" :src="panel.src" :alt="panel.name" />
              <span class="composite__name" :title="panel.name">{{ panel.name }}</span>
              <span class="composite__ops">
                <button
                  type="button"
                  class="composite__op"
                  title="上移（标号跟着变）"
                  :disabled="index === 0"
                  @click="movePanel(panel, -1)"
                >
                  ↑
                </button>
                <button
                  type="button"
                  class="composite__op"
                  title="下移"
                  :disabled="index === store.panels.length - 1"
                  @click="movePanel(panel, 1)"
                >
                  ↓
                </button>
                <button
                  type="button"
                  class="composite__op composite__op--del"
                  title="移出拼图"
                  @click="removePanel(panel)"
                >
                  ×
                </button>
              </span>
            </li>
          </ul>
          <p v-else class="composite__empty">
            还没有子图。上传几张，或从「数据图表」页加进来。
          </p>
        </div>
      </aside>

      <!-- 中：预览 -->
      <section class="composite__mid">
        <div class="composite__bar">
          <span class="composite__hint">{{ previewHint }}</span>
          <span v-if="composing" class="composite__busy">合成中…</span>
        </div>
        <div class="composite__stage">
          <img v-if="previewUrl" class="composite__img" :src="previewUrl" alt="拼图预览" />
          <div v-else-if="composeError" class="composite__error">{{ composeError }}</div>
          <div v-else class="composite__placeholder">
            <p>左边加两张以上的图，这里就会出现拼好的样子</p>
          </div>
        </div>
      </section>

      <!-- 右：版面 + 图注 + 导出 -->
      <aside class="composite__panel">
        <div class="composite__panel-head">
          <span class="composite__panel-title">版面</span>
        </div>
        <div class="composite__panel-body">
          <label class="field">
            <span class="field__label">列数 {{ columns }}</span>
            <el-slider v-model="columns" :min="1" :max="4" :step="1" size="small" />
          </label>

          <label class="field">
            <span class="field__label">单格比例</span>
            <el-radio-group v-model="aspectKey" size="small">
              <el-radio-button
                v-for="item in CELL_ASPECTS"
                :key="item.key"
                :value="item.key"
              >
                {{ item.label }}
              </el-radio-button>
            </el-radio-group>
          </label>

          <div class="field-row">
            <label class="field field--half">
              <span class="field__label">间距 {{ gapMm }}mm</span>
              <el-slider v-model="gapMm" :min="0" :max="8" :step="0.5" size="small" />
            </label>
            <label class="field field--half">
              <span class="field__label">外边距 {{ marginMm }}mm</span>
              <el-slider v-model="marginMm" :min="0" :max="10" :step="0.5" size="small" />
            </label>
          </div>

          <div class="field-row">
            <label class="field field--half">
              <span class="field__label">标号 {{ labelPt }}pt</span>
              <el-slider v-model="labelPt" :min="0" :max="14" :step="1" size="small" />
            </label>
            <label class="field field--half">
              <span class="field__label">图注 {{ captionPt }}pt</span>
              <el-slider v-model="captionPt" :min="6" :max="12" :step="1" size="small" />
            </label>
          </div>

          <label class="field">
            <span class="field__label">统一图注</span>
            <el-input
              v-model="caption"
              type="textarea"
              :rows="3"
              maxlength="400"
              show-word-limit
              placeholder="如：(a) 不同扫描策略的熔池形貌；(b) 残余应力对比。数据来源：本文实验"
            />
            <span class="field__hint">
              整段共用一个开头，不要每条重复「图 1」。留空则不画。
            </span>
          </label>

          <div class="field-row">
            <label class="field field--half">
              <span class="field__label">导出宽</span>
              <el-select v-model="widthMm" size="small">
                <el-option
                  v-for="item in EXPORT_PRESETS.filter((p) => p.widthMm !== null)"
                  :key="item.key"
                  :label="item.label"
                  :value="item.widthMm as number"
                />
              </el-select>
            </label>
            <label class="field field--half">
              <span class="field__label">DPI</span>
              <el-select v-model="dpi" size="small">
                <el-option
                  v-for="option in EXPORT_DPI_OPTIONS"
                  :key="option"
                  :label="`${option}`"
                  :value="option"
                />
              </el-select>
            </label>
          </div>

          <el-button
            class="composite__export"
            type="primary"
            size="small"
            :loading="exporting"
            :disabled="store.panels.length === 0"
            @click="exportPng"
          >
            导出 PNG
          </el-button>
          <el-button
            class="composite__export"
            size="small"
            :loading="savingLibrary"
            :disabled="store.panels.length === 0"
            @click="saveToLibrary"
          >
            存入图库
          </el-button>
        </div>
      </aside>
    </div>

    <!-- 图库选择器（B5-30）：最多再放「还能加几张」张，
         选完直接从图库取字节转 dataURL 塞进 store -->
    <FigureLibraryPicker
      v-model="libraryOpen"
      :max="Math.max(1, 9 - store.panels.length)"
      :excluded-ids="inUseIds"
      @confirm="onLibraryPicked"
    />
  </div>
</template>

<style scoped>
.composite-page {
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.composite {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: 260px minmax(0, 1fr) 264px;
  gap: 20px;
}

.composite__panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-top: 1px solid var(--rule-strong);
}

.composite__panel-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2) 0;
  border-bottom: 1px solid var(--rule);
}

.composite__panel-title {
  font-family: var(--ff-serif);
  font-size: var(--fs-body);
  font-weight: var(--fw-bold);
  color: var(--ink-900);
}

.composite__count {
  color: var(--ink-400);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}

.composite__panel-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--sp-2) 0;
}

.composite__add {
  display: flex;
  gap: var(--sp-2);
}

.composite__file {
  display: none;
}

.composite__tip {
  margin: var(--sp-2) 0 0;
  color: var(--ink-400);
  font-size: var(--fs-micro);
  line-height: var(--lh-sans);
}

.composite__warn {
  margin: var(--sp-2) 0 0;
  padding: var(--sp-2);
  border-left: 2px solid var(--seal);
  background: var(--seal-soft);
  color: var(--seal);
  font-size: var(--fs-micro);
  line-height: var(--lh-sans);
}

.composite__list {
  margin: var(--sp-3) 0 0;
  padding: 0;
  list-style: none;
}

.composite__item {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
  padding: var(--sp-1) 0;
  border-bottom: 1px solid var(--rule);
}

.composite__label {
  flex: 0 0 auto;
  width: 22px;
  color: var(--ink-600);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}

.composite__thumb {
  flex: 0 0 auto;
  width: 40px;
  height: 30px;
  object-fit: cover;
  border: 1px solid var(--rule);
}

.composite__name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--ink-600);
  font-size: var(--fs-micro);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.composite__ops {
  flex: 0 0 auto;
  display: flex;
  gap: 2px;
}

.composite__op {
  width: 18px;
  height: 18px;
  padding: 0;
  border: 1px solid var(--rule);
  border-radius: 0;
  background: transparent;
  color: var(--ink-400);
  font-size: var(--fs-micro);
  line-height: 1;
  cursor: pointer;
}

.composite__op:hover:not(:disabled) {
  border-color: var(--ink-900);
  color: var(--ink-900);
}

.composite__op:disabled {
  opacity: 0.35;
  cursor: default;
}

.composite__op--del:hover:not(:disabled) {
  border-color: var(--seal);
  color: var(--seal);
}

.composite__empty {
  margin: var(--sp-3) 0 0;
  color: var(--ink-400);
  font-size: var(--fs-label);
  line-height: var(--lh-sans);
}

.composite__mid {
  display: flex;
  flex-direction: column;
  min-height: 0;
  gap: var(--sp-2);
}

.composite__bar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  min-height: 22px;
}

.composite__hint {
  color: var(--ink-400);
  font-family: var(--ff-num);
  font-size: var(--fs-micro);
}

.composite__busy {
  color: var(--ink-600);
  font-size: var(--fs-micro);
}

.composite__stage {
  flex: 1;
  min-height: 0;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  overflow: auto;
  padding: var(--sp-2);
  background: var(--paper-1);
}

.composite__img {
  max-width: 100%;
  height: auto;
  border: 1px solid var(--rule);
  background: var(--paper-0);
}

.composite__error {
  align-self: center;
  max-width: 380px;
  padding: var(--sp-3);
  border-left: 2px solid var(--seal);
  background: var(--seal-soft);
  color: var(--seal);
  font-size: var(--fs-label);
  line-height: var(--lh-sans);
}

.composite__placeholder {
  align-self: center;
  color: var(--ink-400);
  font-size: var(--fs-label);
  text-align: center;
}

.composite__placeholder p {
  margin: 0;
}

.field {
  display: block;
  margin-bottom: var(--sp-3);
}

.field-row {
  display: flex;
  gap: var(--sp-2);
}

.field--half {
  flex: 1;
  min-width: 0;
}

.field__label {
  display: block;
  margin-bottom: var(--sp-1);
  color: var(--ink-600);
  font-size: var(--fs-micro);
}

.field__hint {
  display: block;
  margin-top: var(--sp-1);
  color: var(--ink-400);
  font-size: var(--fs-micro);
  line-height: var(--lh-sans);
}

.composite__export {
  width: 100%;
  margin-top: var(--sp-2);
}

@media (max-width: 1366px) {
  .composite {
    grid-template-columns: 220px minmax(0, 1fr) 236px;
    gap: 14px;
  }
}
</style>
