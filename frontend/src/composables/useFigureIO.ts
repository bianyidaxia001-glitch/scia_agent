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
import { composeWithAnnotations, type Annotation } from "@/utils/annotation";
import { CHART_BG } from "@/utils/chart-theme";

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
}

/** 导出倍率：论文插图按 300 dpi 算，3 倍足够放大到单栏宽度不失真。 */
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
  } = state;

  /* ============================================================
     导出 PNG / 回传实验记录
     ============================================================ */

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
    dataUrlToBlob,
  };
}
