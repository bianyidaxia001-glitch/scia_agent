/**
 * 拼图的子图暂存（B5-14）。
 *
 * ## 为什么需要一个跨页 store
 *
 * 子图的来源有两个：**从绘图页「加入拼图」**、**本地上传图片**。
 * 前者发生在 `/figures` 的图表页签里，拼图页在另一个页签 —— 两个页面
 * 之间没有父子关系，靠 props 传不过去。
 *
 * ## 为什么不做服务端存储
 *
 * B5-30「我的图库」才做服务端（`POST/GET /api/v1/figures`）。在那之前
 * 拼图只是「把手上几张图拼一下」，加一张表、一套接口、一次迁移
 * 换不来什么 —— 而它会把 B5-14 拖成跨前后端的大项。
 *
 * ## 持久化：尽力而为，失败要说清
 *
 * 子图是 **dataURL**，一张单栏 8.9cm@300dpi 的 PNG 约 100–300KB（base64 再涨 1/3）。
 * 6 张就接近 1–2MB，而 localStorage 一般只有 5MB —— **双栏 300dpi 存 6 张必然超**。
 *
 * 所以策略是：
 *
 * 1. 尝试写 localStorage，带上限（`MAX_PERSIST_BYTES`）；
 * 2. 写不下就只留在内存，`persisted = false`，页面顶部显示一条提示
 *    「这次的拼图不会在刷新后保留」；
 * 3. **绝不静默截断**：不能「存进去 3 张、另外 3 张悄悄丢了」——
 *    用户下次打开会以为图坏了。
 *
 * 内存里的对象 URL / dataURL 都不需要手动 revoke：dataURL 不自持资源，
 * 而上传的图片也统一转成 dataURL（不用 `URL.createObjectURL`），
 * 省掉「忘了 revoke 就泄漏」这类问题。
 */
import { defineStore } from "pinia";

import type { CompositePanel } from "@/utils/compositeDraw";

const STORAGE_KEY = "scia.composite.panels";
/**
 * 排版参数单独一个键。
 *
 * 与子图分开的理由：子图可能几 MB 而参数不到 1KB。合在一起时，
 * **子图写不进去会连带把参数一起丢掉** —— 那就成了「因为图太大，所以图注也没了」。
 */
const OPTIONS_KEY = "scia.composite.options";

/**
 * 持久化上限：**3MB**。
 *
 * 不取 5MB：localStorage 是共享配额，本项目还在里面存草稿、课题、
 * 自定义样式。占满会让**别的功能**写入失败，而报错发生在别人那里
 * （表现为「绘图草稿存不上」），极难排查。
 */
const MAX_PERSIST_BYTES = 3 * 1024 * 1024;

/**
 * 排版参数。**必须持久化**（2026-12-06 实测）：
 *
 * 只存子图时，用户填好了图注、调好列数，一刷新回到「2 列 × 1 行、图注空白」——
 * 而子图还在，看起来就像「图注被吃掉了」。这些小参数一共不到 1KB，
 * 没有任何理由不存。
 */
export interface CompositeOptions {
  columns: number;
  aspectKey: string;
  gapMm: number;
  marginMm: number;
  labelPt: number;
  captionPt: number;
  labelGapPt: number;
  captionGapMm: number;
  caption: string;
  widthMm: number;
  dpi: number;
}

export const DEFAULT_COMPOSITE_OPTIONS: CompositeOptions = {
  columns: 2,
  aspectKey: "4:3",
  gapMm: 2,
  marginMm: 0,
  labelPt: 9,
  captionPt: 8,
  labelGapPt: 2,
  captionGapMm: 3,
  caption: "",
  widthMm: 178,
  dpi: 300,
};

interface CompositeState {
  panels: CompositePanel[];
  /** 排版参数（列数、间距、字号、图注、导出规格） */
  options: CompositeOptions;
  /** 这次的拼图是否已写入浏览器存储（false 时界面要提示） */
  persisted: boolean;
  /** 上次持久化失败的原因（给提示条用） */
  persistReason: string;
}

function readStored(): { panels: CompositePanel[]; reason: string } {
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return { panels: [], reason: "" };
  }
  if (raw === null) return { panels: [], reason: "" };
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return { panels: [], reason: "" };
    const panels = parsed
      .filter(
        (item): item is Record<string, unknown> =>
          typeof item === "object" && item !== null && typeof item.src === "string",
      )
      .map((item, index) => ({
        id: typeof item.id === "string" && item.id !== "" ? item.id : `p-${index}`,
        src: String(item.src),
        name: typeof item.name === "string" ? item.name : `子图 ${index + 1}`,
      }));
    return { panels, reason: "" };
  } catch {
    // 坏数据就当没有：拼图是附加功能，读不出来不该让页面打不开
    return { panels: [], reason: "" };
  }
}

function readOptions(): CompositeOptions {
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(OPTIONS_KEY);
  } catch {
    return { ...DEFAULT_COMPOSITE_OPTIONS };
  }
  if (raw === null) return { ...DEFAULT_COMPOSITE_OPTIONS };
  try {
    const parsed = JSON.parse(raw) as Partial<CompositeOptions>;
    const merged = { ...DEFAULT_COMPOSITE_OPTIONS };
    // 逐字段只接受同类型的值：localStorage 是旧版本 / 用户能改的地方，
    // 一个 `columns: "三"` 直接写进去会让滑块显示异常且图的列数变成 1
    for (const key of Object.keys(DEFAULT_COMPOSITE_OPTIONS) as (keyof CompositeOptions)[]) {
      const fallback = DEFAULT_COMPOSITE_OPTIONS[key];
      const value = parsed[key];
      if (typeof value === typeof fallback) {
        // @ts-expect-error 同类型收窄后赋给同键是安全的
        merged[key] = value;
      }
    }
    return merged;
  } catch {
    return { ...DEFAULT_COMPOSITE_OPTIONS };
  }
}

function byteLength(text: string): number {
  // 只用于「够不够存」的判断，不需要精确。UTF-16 存 base64 时
  // 每个字符占 2 字节是保守估计（Chrome 的实现确实按 UTF-16 计）
  return text.length * 2;
}

export const useCompositeStore = defineStore("composite", {
  state: (): CompositeState => {
    const stored = readStored();
    return {
      panels: stored.panels,
      options: readOptions(),
      // 从存储读出来的当然是持久化的
      persisted: stored.panels.length > 0,
      persistReason: "",
    };
  },

  getters: {
    count: (state): number => state.panels.length,
  },

  actions: {
    /**
     * 加一张图。返回是否加成功（重复加同一张返回 false）。
     *
     * 用 `src` 判重而不是 id：从绘图页连点两次「加入拼图」拿到的是两个新 id
     * 但同一张图，按 id 判重会加出两份一模一样的子图。
     */
    add(panel: CompositePanel): boolean {
      if (this.panels.some((item) => item.src === panel.src)) return false;
      this.panels.push(panel);
      this.persist();
      return true;
    },

    remove(id: string): void {
      this.panels = this.panels.filter((item) => item.id !== id);
      this.persist();
    },

    /** 上移 / 下移：标号按位置分配，所以顺序即 (a)(b)(c) 的次序。 */
    move(id: string, delta: number): void {
      const index = this.panels.findIndex((item) => item.id === id);
      if (index < 0) return;
      const next = index + delta;
      if (next < 0 || next >= this.panels.length) return;
      const list = [...this.panels];
      const [item] = list.splice(index, 1);
      list.splice(next, 0, item);
      this.panels = list;
      this.persist();
    },

    /** 存排版参数（面板每次改动都会调，数据极小，不做防抖）。 */
    setOptions(patch: Partial<CompositeOptions>): void {
      this.options = { ...this.options, ...patch };
      try {
        window.localStorage.setItem(OPTIONS_KEY, JSON.stringify(this.options));
      } catch {
        // 参数存不上不影响本次使用，且 `persist()` 会另行报子图的问题
      }
    },

    /**
     * 清空子图。**参数不清** —— 「清空拼图」是「把图拿走重新拼」，
     * 不是「把版式设置也重置」。用户刚调好的列数与字号应当留着。
     */
    clear(): void {
      this.panels = [];
      this.persisted = false;
      this.persistReason = "";
      try {
        window.localStorage.removeItem(STORAGE_KEY);
      } catch {
        /* 存储不可用：内存已经清了，无所谓 */
      }
    },

    /**
     * 写 localStorage。失败不抛错，只把 `persisted` 置 false。
     *
     * 空列表时**删掉键**而不是存 `[]`：留着空数组会让下次启动
     * 「读到 0 条」，与「从没存过」在代码里看起来一样，但白占一次解析。
     */
    persist(): void {
      if (this.panels.length === 0) {
        this.persisted = false;
        this.persistReason = "";
        try {
          window.localStorage.removeItem(STORAGE_KEY);
        } catch {
          /* 忽略 */
        }
        return;
      }
      const payload = JSON.stringify(this.panels);
      if (byteLength(payload) > MAX_PERSIST_BYTES) {
        this.persisted = false;
        this.persistReason = `子图总量约 ${Math.round(byteLength(payload) / 1024 / 1024)}MB，超过浏览器能存的上限，刷新后会清空。导出后再继续调整，或减少子图`;
        return;
      }
      try {
        window.localStorage.setItem(STORAGE_KEY, payload);
        this.persisted = true;
        this.persistReason = "";
      } catch {
        this.persisted = false;
        this.persistReason = "浏览器存储写入失败（可能空间已满），刷新后会清空。请先导出";
      }
    },
  },
});
