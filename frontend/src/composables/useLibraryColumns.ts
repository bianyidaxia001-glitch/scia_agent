/**
 * 文献库列设置（C1）：可见性 / 列宽 / 排序记忆。
 *
 * ## 为什么单独一个模块
 *
 * 这三件事都要**持久化**，而持久化最容易出的错不是「存不进去」，
 * 是「存进去了但读回来的形状不对」—— 例如把宽度存成 `"360"` 再当数字用，
 * 或者列名改了之后旧配置里还留着已经不存在的键。
 *
 * 抽成纯函数之后，这些边界能直接单测；留在组件里则只能靠手点。
 *
 * ## 三条口径
 *
 * ### 1. 配置里出现未知列 → 丢弃
 *
 * 列会被删（P2-11 就删过「录入时间」）。旧配置里留着它的键无害，
 * 但**新增列不会被自动打开** —— 因为「可见性」如果是
 * 「不在配置里就算隐藏」，那加一列之后老用户永远看不到它。
 * 所以判据写成「有显式 false 才隐藏，否则用该列的 defaultVisible」。
 *
 * ### 2. 列宽有下限
 *
 * `el-table` 允许把列拖到 0 宽（拖到表头左边界），那一列就"消失"了，
 * 而用户不知道是自己拖没的。给每列一个下限，拖不过去。
 *
 * ### 3. 排序记忆存的是**后端认识的字段名**
 *
 * `documentSort.ts` 里有 `SORTABLE` 白名单。存进去的 prop 必须在这份白名单里，
 * 否则「记住的排序」发到后端会被忽略，表现为「设了排序，刷新后没了」。
 */

import { computed, type Ref } from "vue";

import { usePreference } from "@/composables/usePreference";

/** 可配置的列。`key` 一旦定下不要再改 —— 它是持久化配置里的键。 */
export interface ColumnSpec {
  key: string;
  label: string;
  /** 首次进入时的可见性 */
  defaultVisible: boolean;
  /** 首次进入时的宽度（px）。`null` 表示由内容决定（min-width 列） */
  defaultWidth: number | null;
  /** 拖窄时的下限 */
  minWidth: number;
}

/**
 * 文献库的六个数据列。
 *
 * 不含「选择框」与「操作」：前者是行选择（关掉就没法批量操作），
 * 后者是唯一可发现的入口（关掉等于功能消失）。这两列在设计上就不该可配。
 */
export const LIBRARY_COLUMNS: ColumnSpec[] = [
  {
    key: "title",
    label: "标题",
    defaultVisible: true,
    defaultWidth: null,
    minWidth: 220,
  },
  { key: "year", label: "年份", defaultVisible: true, defaultWidth: 80, minWidth: 60 },
  {
    key: "venue",
    label: "期刊 / 会议",
    defaultVisible: true,
    defaultWidth: 140,
    minWidth: 90,
  },
  { key: "tags", label: "标签", defaultVisible: true, defaultWidth: 128, minWidth: 90 },
  { key: "source", label: "来源", defaultVisible: true, defaultWidth: 96, minWidth: 72 },
  {
    key: "scope",
    label: "可见范围",
    defaultVisible: true,
    defaultWidth: 88,
    minWidth: 72,
  },
];

export interface ColumnConfig {
  /** 显式隐藏的列（不在里面的用 defaultVisible） */
  hidden: string[];
  /** 用户拖过的列宽；没拖过的列不在里面 */
  widths: Record<string, number>;
}

export const DEFAULT_COLUMN_CONFIG: ColumnConfig = { hidden: [], widths: {} };

/** 判断某列是否可见。未知 key 一律 false（不认识的列不该渲染）。 */
export function isColumnVisible(config: ColumnConfig, key: string): boolean {
  const spec = LIBRARY_COLUMNS.find((item) => item.key === key);
  if (spec === undefined) return false;
  if (config.hidden.includes(key)) return false;
  return spec.defaultVisible;
}

/**
 * 取某列的实际宽度。
 *
 * 三级回落：用户拖过的 → 该列默认 → 该列下限。
 * 每次都 clamp 到 `[minWidth, +∞)`：配置可能被手改坏（写成 30），
 * 而 30px 的标题列会让整张表看起来像渲染失败。
 */
export function columnWidth(config: ColumnConfig, key: string): number | null {
  const spec = LIBRARY_COLUMNS.find((item) => item.key === key);
  if (spec === undefined) return null;
  const stored = config.widths[key];
  if (typeof stored !== "number" || !Number.isFinite(stored)) return spec.defaultWidth;
  return Math.max(spec.minWidth, Math.round(stored));
}

/** 把一次拖动记进配置。宽度取整并夹到下限。 */
export function withColumnWidth(
  config: ColumnConfig,
  key: string,
  width: number,
): ColumnConfig {
  const spec = LIBRARY_COLUMNS.find((item) => item.key === key);
  if (spec === undefined || !Number.isFinite(width)) return config;
  const clamped = Math.max(spec.minWidth, Math.round(width));
  return { ...config, widths: { ...config.widths, [key]: clamped } };
}

/** 切换某列可见性。不允许隐藏到「一列数据都不剩」。 */
export function withColumnToggled(config: ColumnConfig, key: string): ColumnConfig {
  const spec = LIBRARY_COLUMNS.find((item) => item.key === key);
  if (spec === undefined) return config;

  const visibleNow = isColumnVisible(config, key);
  if (visibleNow) {
    /* 至少要留一列。全关掉之后表格只剩选择框与操作列，
       而那看着像「数据加载失败」而不是「我关掉了所有列」。 */
    const remaining = LIBRARY_COLUMNS.filter(
      (item) => item.key !== key && isColumnVisible(config, item.key),
    );
    if (remaining.length === 0) return config;
    return { ...config, hidden: [...config.hidden, key] };
  }
  return { ...config, hidden: config.hidden.filter((item) => item !== key) };
}

/** 恢复默认（可见性 + 列宽一起）。 */
export function resetColumnConfig(): ColumnConfig {
  return { hidden: [], widths: {} };
}

/* ---------------- 排序记忆 ---------------- */

/** 后端 `SORTABLE` 白名单的镜像。存进来的 prop 必须在这里面。 */
const SORTABLE_PROPS = ["created_at", "year", "title", "venue"] as const;

export interface SortMemory {
  /** 空串 = 不排序（后端默认顺序） */
  prop: string;
  /** `ascending` / `descending` / null */
  order: "ascending" | "descending" | null;
}

export const DEFAULT_SORT_MEMORY: SortMemory = { prop: "", order: null };

/**
 * 校验读回来的排序记忆。
 *
 * 三件事都可能变：列被改成不可排（`sortable` 去掉）、后端白名单调整、
 * 手动改坏了 localStorage。任何一项不成立都回落到「不排序」——
 * 那是这个功能唯一安全的默认值（打开页面看到的就是后端的默认顺序）。
 */
export function sanitizeSort(value: unknown): SortMemory {
  if (value === null || typeof value !== "object") return DEFAULT_SORT_MEMORY;
  const raw = value as { prop?: unknown; order?: unknown };
  const prop = typeof raw.prop === "string" ? raw.prop : "";
  const order = raw.order;
  if (prop === "" || order === null || order === undefined) return DEFAULT_SORT_MEMORY;
  if (!SORTABLE_PROPS.includes(prop as (typeof SORTABLE_PROPS)[number])) {
    return DEFAULT_SORT_MEMORY;
  }
  if (order !== "ascending" && order !== "descending") return DEFAULT_SORT_MEMORY;
  return { prop, order };
}

/* ---------------- 组合式包装 ---------------- */

/**
 * 文献库的列状态。
 *
 * schema 版本给到 2：v1 是设想中的「14 列」形态（含已被删掉的「添加日期」
 * 与从未存在的「阅读状态」）。改成现在这 6 列之后结构与 v1 不同，
 * 老配置必须丢弃 —— 否则会读到一堆已经不存在的列名。
 */
export function useLibraryColumns(): {
  config: Ref<ColumnConfig>;
  visible: (key: string) => boolean;
  width: (key: string) => number | null;
  toggle: (key: string) => void;
  resize: (key: string, width: number) => void;
  reset: () => void;
  sort: Ref<SortMemory>;
  rememberSort: (payload: { prop: string | null; order: string | null }) => void;
} {
  const config = usePreference<ColumnConfig>({
    key: "library.columns",
    defaultValue: DEFAULT_COLUMN_CONFIG,
    version: 2,
    /* 结构校验：`hidden` 必须是数组、`widths` 必须是对象。
       只看版本号发现不了「手改坏了」。 */
    validate: (value) => {
      if (value === null || typeof value !== "object") return false;
      const raw = value as { hidden?: unknown; widths?: unknown };
      return Array.isArray(raw.hidden) && typeof raw.widths === "object" && raw.widths !== null;
    },
  });

  /* 排序记忆的合法性只判**形状**，不判值：值不合法（例如存了一个
     已不可排的 prop）会在读出来时由 `sanitizeSort` 收成「不排序」。
     两处都判的话，改白名单之后老配置会被整条丢掉 —— 而其中 `order`
     那一半其实还能用。 */
  const sort = usePreference<SortMemory>({
    key: "library.sort",
    defaultValue: DEFAULT_SORT_MEMORY,
    version: 1,
    validate: (value) => {
      if (value === null || typeof value !== "object") return false;
      const raw = value as { prop?: unknown; order?: unknown };
      const orderOk = raw.order === null || raw.order === "ascending" || raw.order === "descending";
      return typeof raw.prop === "string" && orderOk;
    },
  });

  return {
    config,
    visible: (key: string) => isColumnVisible(config.value, key),
    width: (key: string) => columnWidth(config.value, key),
    toggle: (key: string) => {
      config.value = withColumnToggled(config.value, key);
    },
    resize: (key: string, width: number) => {
      config.value = withColumnWidth(config.value, key, width);
    },
    reset: () => {
      config.value = resetColumnConfig();
    },
    sort: computed(() => sanitizeSort(sort.value)),
    rememberSort: (payload) => {
      sort.value = sanitizeSort({
        prop: payload.prop ?? "",
        order: payload.order,
      });
    },
  };
}
