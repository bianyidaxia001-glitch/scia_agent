/**
 * 科研绘图的输入输出：导出 PNG + 从实验记录取数 + 回传实验记录（2026-11-22 拆出）。
 *
 * 三件事放一起不是凑数：**回传要先导出**（`doUpload` 里拿 `exportDataUrl()` 的
 * dataURL 转 Blob 再上传），拆开会多一层没意义的转手。
 *
 * ## 与主状态的关系
 *
 * 只有「取数」会反向写主状态（把对比结果变成 rows / series / title / 轴名 / 图型），
 * 因为取数的产出就是一张图。其余都是只读。
 */
import * as echarts from "echarts/core";
import type { ECharts } from "echarts/core";
import { ElMessage } from "element-plus";
import { computed, ref, type ComputedRef, type Ref } from "vue";

import {
  apiCompareExperiment,
  apiListExperiments,
  apiUploadExperimentFigure,
  type ExperimentRecord,
} from "@/api/experiments";
import { useAuthStore } from "@/stores/auth";
import type { ChartKind, DataRow, SeriesCfg } from "@/types/figure";
import { apiStampPngDpi } from "@/api/figures";
import { composeWithAnnotations, type Annotation } from "@/utils/annotation";
import { CHART_BG } from "@/utils/chart-theme";
import { RATIO_VALUES } from "@/constants/figure";
import {
  DEFAULT_EXPORT_DPI,
  DEFAULT_EXPORT_WIDTH_MM,
  computeExportSize,
} from "@/utils/exportSize";

export interface FigureIOState {
  /** useECharts 的就绪标记：没就绪时导出会拿到半张图 */
  ready: Ref<boolean>;
  getChart: () => ECharts | null;
  annotations: Ref<Annotation[]>;
  /** 工具栏上显示的导出尺寸（px） */
  exportHint: ComputedRef<string>;
  rows: Ref<DataRow[]>;
  series: Ref<SeriesCfg[]>;
  title: Ref<string>;
  subtitle: Ref<string>;
  xName: Ref<string>;
  yName: Ref<string>;
  kind: Ref<ChartKind>;
  /** 画布比例（B5-12：导出高度按它推） */
  ratio: Ref<"16:9" | "4:3" | "1:1" | "3:4">;
}

/** 旧导出倍率。**只给回传实验记录用**（那里要的是「看得清」的预览图），
 *  文件导出一律走 `computeExportSize`（B5-12）。 */
const EXPORT_SCALE = 3;

export function useFigureIO(state: FigureIOState) {
  const {
    ready,
    getChart,
    annotations,
    exportHint,
    rows,
    series,
    title,
    subtitle,
    xName,
    yName,
    kind,
    ratio,
  } = state;

  /* ============================================================
     导出 PNG / 回传实验记录
     ============================================================ */

  /* ---------------- 导出尺寸（B5-12） ----------------
   *
   * 旧实现按「画布 CSS 宽 × 3」算像素，于是**同一份草稿在不同屏幕上
   * 导出大小不同**。投稿要求「单栏 8.9cm / 300dpi」时永远卡不准，
   * 而且用户很难想到原因在自己屏幕。
   *
   * 现在改成「物理尺寸 + dpi → 像素」，与屏幕无关：
   * 同一份草稿在 1366 和 2560 的屏上导出的文件字节级一致。
   */
  const exportWidthMm = ref(DEFAULT_EXPORT_WIDTH_MM);
  const exportDpi = ref(DEFAULT_EXPORT_DPI);
  const exportOpen = ref(false);

  function stamp(): string {
    const d = new Date();
    const pad = (n: number): string => String(n).padStart(2, "0");
    return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}`;
  }

  function exportDataUrl(): string | null {
    const chart = getChart();
    if (chart === null || !ready.value) {
      ElMessage.warning("图还没画好，稍等一下再导出");
      return null;
    }
    return chart.getDataURL({
      type: "png",
      pixelRatio: EXPORT_SCALE,
      backgroundColor: CHART_BG,
    });
  }

  /**
   * 按物理尺寸重绘一张图，返回 dataURL。
   *
   * ## 为什么要「另建一个隐藏实例」
   *
   * 不能简单调 `chart.resize({width})` 再导 —— 那会把用户屏幕上的画布
   * 一起改掉（图突然变形），导完还得改回来，中间有闪动。
   *
   * 也不建议 `getDataURL({pixelRatio})` 硬拉：pixelRatio 是把当前像素放大，
   * 字体会跟着变粗、线宽跟着变宽（矢量缩放和位图放大的区别）。
   * 要「按 300dpi 的物理尺寸重新排版一遍」，就必须用目标像素重建实例。
   *
   * ## `ssr: true` + 脱离 DOM
   *
   * `echarts.init(null, ...)` 建的是一个不挂 DOM 的实例，既能出图又不闪。
   * 这要求所有组件都已注册 —— 正是 B5-1 那批补注册的另一个用处。
   */
  function renderAtSize(widthPx: number, heightPx: number, renderer: "canvas" | "svg"): string {
    const chart = getChart();
    const option = chart?.getOption();
    if (!chart || !option) {
      throw new Error("图还没画好");
    }

    /* ---------------------------------------------------------------
     * ⚠️ canvas 渲染器**不能** `echarts.init(null, ...)`（2026-12-06 实测）
     *
     * B5-12 的原始写法是 `echarts.init(null, null, {renderer, ssr: true, ...})`，
     * 对 SVG 有效 —— 但走 canvas 时直接抛：
     *
     *     TypeError: Cannot read properties of null (reading 'nodeName')
     *
     * 根因在 zrender 的 `CanvasPainter` 构造函数第一行：
     *
     *     var singleCanvas = !root.nodeName || root.nodeName.toUpperCase() === 'CANVAS';
     *
     * `root` 是 null 就炸。**只有 SVGPainter 支持「不要 root」的 ssr 模式**
     * （它有 `ssrOnly` 分支），CanvasPainter 必须有 canvas 元素。
     *
     * 后果很具体：**「导出 PNG」从 B5-12 起一直是坏的**，点下去只弹
     * 「导出失败：Cannot read properties of null (reading 'nodeName')」，
     * 而「导出 SVG」一直正常 —— 所以对照着试会觉得「PNG 那条路应该也行」。
     * 本项（B5-14）要复用它生成子图，才把它暴露出来。
     *
     * 正解：给一个**脱离文档的 canvas 元素**。CanvasPainter 会走
     * `singleCanvas` 分支（直接在它上面画），不 append 到 DOM 也就不会闪。
     * 同时必须显式 `devicePixelRatio: 1` —— 否则在 2x 屏上
     * `rootCanvas.width = width * dpr` 会把成品放大一倍（像素数超出设定值）。
     * --------------------------------------------------------------- */
    const host = renderer === "canvas" ? document.createElement("canvas") : null;
    const target = echarts.init(host, null, {
      renderer,
      ssr: true,
      width: widthPx,
      height: heightPx,
      ...(renderer === "canvas" ? { devicePixelRatio: 1 } : {}),
    });
    try {
      target.setOption(option as never, true);
      if (renderer === "svg") {
        return target.renderToSVGString();
      }
      return target.getDataURL({
        type: "png",
        // 像素数已经由 widthPx / devicePixelRatio=1 决定，这里再放大就重复了
        pixelRatio: 1,
        backgroundColor: CHART_BG,
      });
    } finally {
      target.dispose();
    }
  }

  /** 目标像素（按当前画布比例）。 */
  function exportSizeNow() {
    return computeExportSize(exportWidthMm.value, exportDpi.value, RATIO_VALUES[ratio.value]);
  }

  /**
   * 导出 SVG（B5-10）。
   *
   * ## 为什么不能对 canvas 实例调 `getDataURL({type: 'svg'})`
   *
   * 它会**静默返回 PNG**（`data:image/png;base64,...`）。存成 .svg 也能打开，
   * 但 Illustrator 里是一张位图 —— 用户要到投稿时发现「图放大会糊」才知道。
   * 所以必须用 SVG 渲染器另建实例（`renderer: "svg"`）。
   */
  async function exportSvg(): Promise<void> {
    try {
      const size = exportSizeNow();
      const svg = renderAtSize(size.widthPx, size.heightPx, "svg");
      // 补上物理尺寸单位：Illustrator / Inkscape 打开时按 mm 显示，
      // 而不是按像素（那样「8.9cm」在软件里显示成 1051px，用户以为错了）
      const withUnits = svg.replace(
        /<svg([^>]*?)width="([\d.]+)"([^>]*?)height="([\d.]+)"/,
        `<svg$1width="${size.widthMm}mm"$3height="${size.heightMm}mm"`,
      );
      const blob = new Blob([withUnits], { type: "image/svg+xml;charset=utf-8" });
      download(blob, `科研配图_${stamp()}.svg`);
      ElMessage.success(
        `已导出 SVG（矢量，${size.widthMm}×${size.heightMm} mm，可用 Illustrator 编辑文字）`,
      );
      exportOpen.value = false;
    } catch (error) {
      ElMessage.error(`导出 SVG 失败：${error instanceof Error ? error.message : "未知原因"}`);
    }
  }

  function download(blob: Blob, filename: string): void {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    // 立刻 revoke 会让下载在部分浏览器里中断（点击还在队列里），延后一拍
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  /**
   * 导出 PNG（B5-11 + B5-12）。
   *
   * 三步：按物理尺寸重绘 → 合成标注 → 后端写 dpi。
   *
   * ## 为什么写 dpi 要失败可降级
   *
   * 后端挂了或网络断了，图还是该给用户 —— 只是 dpi 显示成 72。
   * 所以那一步失败只警告「png 已导出但没写 dpi，投稿前重试一次」，
   * 不整个报错。反过来说：**不能悄悄跳过**，用户必须知道这个文件不合规。
   */
  /**
   * 按导出口径生成 dataURL（含标注合成），**不下载、不写 dpi**。
   *
   * ## 为什么抽出来
   *
   * 两个消费方需要同一份东西：① 「导出 PNG」要下载它；② 「加入拼图」（B5-14）
   * 要把它塞进 store 当子图。若各写一遍，「拼图里的那张图」和「导出的那张图」
   * 会在像素尺寸、标注有无上悄悄分叉 —— 用户拼完导出发现跟单独导出不一样。
   *
   * 标注合成失败只警告并退回不带标注的图：那是降级，不该让整条路断掉。
   */
  async function buildExportDataUrl(): Promise<{ dataUrl: string; size: ReturnType<typeof exportSizeNow> }> {
    const size = exportSizeNow();
    const base = renderAtSize(size.widthPx, size.heightPx, "canvas");
    if (annotations.value.length === 0) return { dataUrl: base, size };
    try {
      const composed = await composeWithAnnotations(
        base,
        annotations.value,
        size.widthPx,
        size.heightPx,
      );
      return { dataUrl: composed, size };
    } catch {
      ElMessage.warning("标注合成失败，已导出不带标注的图");
      return { dataUrl: base, size };
    }
  }

  async function exportPngAtSize(): Promise<void> {
    try {
      const size = exportSizeNow();
      const built = await buildExportDataUrl();
      const finalUrl = built.dataUrl;

      let blob = dataUrlToBlob(finalUrl);
      let dpiStamped = false;
      try {
        blob = await apiStampPngDpi(blob, size.dpi);
        dpiStamped = true;
      } catch {
        // 降级不静默：用户必须知道这份文件不合投稿要求
        ElMessage.warning(
          `PNG 已导出，但没能写入 ${size.dpi} dpi（文件会显示 72 dpi）。投稿前请再导出一次`,
        );
      }

      download(blob, `科研配图_${stamp()}.png`);
      if (dpiStamped) {
        ElMessage.success(
          `已导出 PNG（${size.widthPx}×${size.heightPx} px · ${size.widthMm}×${size.heightMm} mm · ${size.dpi} dpi` +
            (annotations.value.length > 0 ? `，含 ${annotations.value.length} 条标注` : "") +
            "）",
        );
      }
      exportOpen.value = false;
    } catch (error) {
      ElMessage.error(`导出失败：${error instanceof Error ? error.message : "未知原因"}`);
    }
  }

  async function exportPng(): Promise<void> {
    const dataUrl = exportDataUrl();
    if (dataUrl === null) {
      return;
    }

    /* 有标注就要合成：ECharts 的 getDataURL 只导图表本身，画不上我们这层。
       合并后的尺寸必须和 ECharts 导出的像素尺寸一致，否则标注比例会错 ——
       getDataURL 的 pixelRatio 是 EXPORT_SCALE，所以宽高都乘它。 */
    let finalUrl = dataUrl;
    if (annotations.value.length > 0) {
      const chart = getChart();
      if (chart !== null) {
        try {
          finalUrl = await composeWithAnnotations(
            dataUrl,
            annotations.value,
            Math.round(chart.getWidth() * EXPORT_SCALE),
            Math.round(chart.getHeight() * EXPORT_SCALE),
          );
        } catch {
          ElMessage.warning("标注合成失败，已导出不带标注的图");
        }
      }
    }

    const a = document.createElement("a");
    a.href = finalUrl;
    a.download = `科研配图_${stamp()}.png`;
    a.click();
    ElMessage.success(
      annotations.value.length > 0
        ? `已导出 PNG（含 ${annotations.value.length} 条标注，${exportHint.value}）`
        : `已导出 PNG（${exportHint.value}）`,
    );
  }

  function dataUrlToBlob(dataUrl: string): Blob {
    const comma = dataUrl.indexOf(",");
    const head = dataUrl.slice(0, comma);
    const body = dataUrl.slice(comma + 1);
    const mime = /:(.*?);/.exec(head)?.[1] ?? "image/png";
    const binary = window.atob(body);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    return new Blob([bytes], { type: mime });
  }

  /* ---- 实验记录选择（取数与回传共用一份列表） ---- */

  const records = ref<ExperimentRecord[]>([]);
  const recordsLoading = ref(false);
  const recordError = ref("");

  const auth = useAuthStore();
  const myId = computed<string>(() => auth.user?.id ?? "");

  /** 自己的记录才能写。后端写路径严格按 owner 判定（连 admin 也不例外），
      所以别人的记录能取数、不能回传，必须在下拉里就说清楚，
      否则用户会看到一句「实验记录不存在」，以为接口坏了。 */
  function canWrite(item: ExperimentRecord): boolean {
    return myId.value !== "" && item.owner_id === myId.value;
  }

  /** 记录的下拉标签带上指标数：4 条记录里可能只有 1 条录了指标，
      不标出来用户挨个试一遍才发现「没匹配到数值」，白等 5 秒。 */
  function recordLabel(item: ExperimentRecord): string {
    const n = item.metrics.length;
    const metric = n === 0 ? "无指标" : `${n} 项指标`;
    return canWrite(item) ? `${item.title}（${metric}）` : `${item.title}（${metric}·他人记录）`;
  }

  async function loadRecords(): Promise<void> {
    if (recordsLoading.value) {
      return;
    }
    recordsLoading.value = true;
    recordError.value = "";
    try {
      const data = await apiListExperiments({ page_size: 50 });
      // 有指标的排前面：没指标的取不出图，不该占第一个位置
      records.value = [...data.items].sort((x, y) => y.metrics.length - x.metrics.length);
      if (data.items.length === 0) {
        recordError.value = "还没有实验记录，先在「实验对比辅助」里建一条";
      }
    } catch {
      recordError.value = "读不到实验记录（后端未启动或网络异常）";
    } finally {
      recordsLoading.value = false;
      pickWritableRecord();
    }
  }

  /* ---- 取数 ---- */

  const importOpen = ref(false);
  const importPicking = ref(false);
  const importRecordId = ref("");
  const importError = ref("");

  function openImport(): void {
    importOpen.value = true;
    importError.value = "";
    if (records.value.length === 0) {
      void loadRecords();
    }
  }

  /**
   * 从实验对比结果生成图表数据。
   *
   * 用 `apiCompareExperiment` 而不是只读 `metrics_key`：前者把文献里抽到的数值也带回来了，
   * 「本实验 vs 文献最高」两条系列才画得出来——这正是科研配图最常用的那种图。
   */
  async function applyImport(): Promise<void> {
    if (importRecordId.value === "") {
      importError.value = "先选一条实验记录";
      return;
    }
    importPicking.value = true;
    importError.value = "";
    try {
      const compared = await apiCompareExperiment(importRecordId.value);
      const usable = compared.rows.filter(
        (row) => row.mine !== null || row.literature_best !== null,
      );
      if (usable.length === 0) {
        importError.value = "这条记录的指标在文献里没匹配到数值，换一条或手动填";
        return;
      }
      rows.value = usable.slice(0, 12).map((row) => ({
        category: row.metric,
        a: row.mine,
        b: row.literature_best,
        c: null,
      }));
      series.value = [
        { name: "本实验", show: true },
        { name: "文献最高", show: true },
        { name: "系列 3", show: false },
      ];
      const record = records.value.find((item) => item.id === importRecordId.value);
      title.value = record?.title ?? "实验指标对比";
      subtitle.value = `文献对比 · ${usable.length} 项指标`;
      xName.value = "指标";
      yName.value = "数值";
      kind.value = "bar";
      importOpen.value = false;
      ElMessage.success(`已导入 ${usable.length} 项指标`);
    } catch (error) {
      importError.value = error instanceof Error ? error.message : "对比失败，请重试";
    } finally {
      importPicking.value = false;
    }
  }

  /* ---- 回传 ---- */

  const uploadOpen = ref(false);
  const uploadRecordId = ref("");
  const uploadName = ref("");
  const uploading = ref(false);
  const uploadError = ref("");

  function openUpload(): void {
    uploadOpen.value = true;
    uploadError.value = "";
    uploadName.value = `科研配图_${stamp()}.png`;
    if (records.value.length === 0) {
      void loadRecords();
    }
    // 预选第一条自己能写的记录：admin 看得到别人的记录，默认选中会直接撞 404
    pickWritableRecord();
  }

  /** 记录是异步来的，对话框先开、列表后到，所以加载完要再补一次预选。 */
  function pickWritableRecord(): void {
    if (uploadRecordId.value !== "") {
      return;
    }
    const writable = records.value.find((item) => canWrite(item));
    if (writable !== undefined) {
      uploadRecordId.value = writable.id;
    }
  }

  async function doUpload(): Promise<void> {
    if (uploadRecordId.value === "") {
      uploadError.value = "先选一条实验记录";
      return;
    }
    const dataUrl = exportDataUrl();
    if (dataUrl === null) {
      return;
    }
    const blob = dataUrlToBlob(dataUrl);
    const name = uploadName.value.trim() === "" ? `科研配图_${stamp()}.png` : uploadName.value.trim();
    uploading.value = true;
    uploadError.value = "";
    try {
      await apiUploadExperimentFigure(
        uploadRecordId.value,
        new File([blob], name, { type: "image/png" }),
      );
      uploadOpen.value = false;
      ElMessage.success("已回传到实验记录，在该记录的「图表」区可以查看");
      // 图表数变了，取数对话框的「N 项指标」后缀要跟着更新
      void loadRecords();
    } catch (error) {
      // 后端写路径对「不存在」与「不是自己的」统一回 404，这里翻成人话
      const message = error instanceof Error ? error.message : "上传失败，请重试";
      uploadError.value = /不存在/.test(message)
        ? "这条记录不是你创建的，只能取数不能回传。换成自己的记录再试"
        : message;
    } finally {
      uploading.value = false;
    }
  }
  return {
    buildExportDataUrl,
    records,
    recordsLoading,
    recordError,
    canWrite,
    recordLabel,
    loadRecords,
    importOpen,
    importPicking,
    importRecordId,
    importError,
    openImport,
    applyImport,
    uploadOpen,
    uploadRecordId,
    uploadName,
    uploading,
    uploadError,
    openUpload,
    doUpload,
    stamp,
    exportDataUrl,
    exportPng,
    /** 按物理尺寸导出 PNG（B5-11 / B5-12）。工具栏的「导出」按钮走这个 */
    exportPngAtSize,
    /** 导出 SVG（B5-10） */
    exportSvg,
    exportOpen,
    exportWidthMm,
    exportDpi,
    exportSizeNow,
    dataUrlToBlob,
  };
}
