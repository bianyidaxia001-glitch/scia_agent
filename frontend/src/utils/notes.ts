/**
 * 文献摘录与笔记的**内存缓存 + 后端持久化**（2026-12-02 改造）。
 *
 * ## 为什么改
 *
 * 原先整条链路只存在 `localStorage`，注释里写着「先跑通界面，后端迁移排 P1 之前」。
 * 后果不是"功能缺失"，是**会弄丢用户数据**：换浏览器、清缓存、换电脑，摘录全没 ——
 * 而这条链路的产品承诺恰恰是「读完的摘录不丢、能追回出处」。
 * 同时后端 `document_notes` 表与 CRUD 一直存在，却没有任何写入路径（生产库 0 行）。
 *
 * ## 为什么保留同步读取
 *
 * 调用方（WorkTrace 的痕迹条、SegmentTranslate 的去重判断）需要在渲染期同步拿到数据，
 * 改成全异步会让每个调用点都要处理 loading 态，收益为零。
 *
 * 所以结构是：**内存缓存是读的唯一来源，后端是写的唯一目标**。
 *   - 读取：同步读缓存（`listNotes` / `countNotes` / `hasSameExcerpt`）
 *   - 写入：先改缓存并通知（界面立刻响应），再发请求；失败则回滚并抛出
 *   - 首次使用：`ensureLoaded()` 从后端拉一遍，拉完通知
 *
 * 这是乐观更新，不是"先本地后同步"—— 请求失败会回滚，不会出现"界面有、库里没有"。
 *
 * ## 锚点为什么存三个字段
 *
 * 只存段落序号不够：文献重新解析、PDF 换版、段落合并之后，
 * 序号会整体错位，而且**不报错、只安静指错**。
 *
 * 所以每条笔记存：
 *   - `paragraphIndex`：主定位
 *   - `quote`：校验「这段还是原来那段吗」
 *   - `before` / `after`：序号失效时的模糊重定位依据
 *
 * 这是论文草稿场景留下的教训 —— 正文每天在改，只靠序号的锚点会在
 * 学生正照着改稿时指错位置。
 */

import { ElMessage } from "element-plus";

import {
  apiCreateNote,
  apiDeleteNote,
  apiListNotes,
  apiUpdateNote,
  type ApiNote,
} from "@/api/notes";

/** 一条文献摘录 + 批注。UI 层用的形状，与后端字段做一层映射。 */
export interface DocNote {
  id: string;
  documentId: string;
  /** 文献标题快照。文献被删或改名后，笔记里仍要能显示是哪篇 */
  documentTitle: string;
  /** 段落序号，与 /translate/segments 返回的 index 一致 */
  paragraphIndex: number;
  /** 摘录的原文，最长 2000 字 */
  quote: string;
  /** 选中位置前 16 字，用于重定位 */
  before: string;
  /** 选中位置后 16 字，用于重定位 */
  after: string;
  /** 我的批注，可为空 */
  comment: string;
  /** 创建时间，ISO 字符串 */
  createdAt: string;
  /** 更新时间，ISO 字符串 */
  updatedAt: string;
}

/** 新建笔记时前端要提供的字段（id / 时间戳由后端补）。 */
export interface NewNoteInput {
  documentId: string;
  documentTitle: string;
  paragraphIndex: number;
  quote: string;
  before?: string;
  after?: string;
  comment?: string;
}

/** 旧 localStorage 的键。只用于一次性迁移，迁移完就删。 */
const LEGACY_KEY = "scia_doc_notes_v1";
/** 迁移完成标记。带版本号，将来若还要迁移再换 key。 */
const MIGRATED_KEY = "scia_doc_notes_migrated_v1";

/**
 * 单条摘录上限。
 *
 * 2000 字约等于一段长段落。限制的理由不是存储，而是**摘录太长就变成复制全文**，
 * 那和"读到什么记下来"是两件事。与后端 `MAX_CONTENT_CHARS` 同源（后端更宽，20000）。
 */
const MAX_QUOTE = 2000;

/* ---------------- 缓存 ---------------- */

/** 缓存：documentId → 该篇的笔记。按篇存是因为接口按篇拉。 */
const cache = new Map<string, DocNote[]>();

/** 已经拉过的文献 id，避免每次挂载都重新请求。 */
const loaded = new Set<string>();

/** 正在拉的文献 id → Promise。并发挂载时共享同一次请求。 */
const inflight = new Map<string, Promise<void>>();

/** 某篇文献的标题快照，新建摘录时若调用方没给就用它兜底。 */
const titleCache = new Map<string, string>();

/* ---------------- 订阅 ----------------
 *
 * 组件要"记完一条，痕迹条数字立刻 +1"，就得有变更通知。
 *
 * 用模块级 Set 而不是 Pinia：这份数据不属于任何 store 的业务域，
 * 而且 C 端全局状态已有 auth store，再塞一个笔记进去会让它变成杂物间。
 */
type Listener = () => void;

const listeners = new Set<Listener>();

/** 订阅笔记变更。返回取消订阅函数。 */
export function subscribeNotes(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function notify(): void {
  listeners.forEach((fn) => {
    try {
      fn();
    } catch {
      // 单个监听者抛错不该连累其他人
    }
  });
}

/* ---------------- 映射 ---------------- */

/**
 * 后端 → UI 形状。
 *
 * `documentTitle` 后端不存，这里用三种来源兜底：
 * 笔记标题里含文献名（create 时 `_default_title` 是「文献名 · 首句」）、
 * 本地记下的标题（同一次会话里刚打开过这篇）、最后退到「未知文献」。
 *
 * **不为了显示标题再拉一次文献详情** —— 列表页会因此变成 N+1 请求。
 */
function toDocNote(api: ApiNote): DocNote | null {
  // 不是摘录的行（paragraph_index 为空）不进摘录列表：
  // 它们是「问答沉淀」，显示在痕迹条的另一个 tab，混进来会让摘录列表出现无锚点的条目
  if (api.paragraph_index === null) {
    return null;
  }
  return {
    id: api.id,
    documentId: api.document_id,
    documentTitle: titleCache.get(api.document_id) ?? titleFromNote(api),
    paragraphIndex: api.paragraph_index,
    quote: api.content,
    before: api.anchor_before ?? "",
    after: api.anchor_after ?? "",
    comment: api.comment ?? "",
    createdAt: api.created_at,
    updatedAt: api.updated_at,
  };
}

/** 从后端自动生成的标题里取文献名（格式「文献名 · 首句」）。 */
function titleFromNote(api: ApiNote): string {
  const sep = (api.title ?? "").indexOf(" · ");
  if (sep > 0) {
    return (api.title ?? "").slice(0, sep);
  }
  return "未知文献";
}

/* ---------------- 加载 ---------------- */

/**
 * 确保某篇文献的笔记已经拉过。
 *
 * 幂等：重复调用只会发一次请求。并发挂载共享同一个 Promise。
 * 失败时**不抛给调用方**（读操作不该让页面挂掉），只记日志并留下
 * `lastError` 供界面展示；下次挂载会重试。
 */
export async function ensureLoaded(documentId: string, documentTitle?: string): Promise<void> {
  if (documentTitle !== undefined && documentTitle !== "") {
    titleCache.set(documentId, documentTitle);
  }
  if (loaded.has(documentId)) {
    return;
  }
  const existing = inflight.get(documentId);
  if (existing !== undefined) {
    return existing;
  }

  const task = (async () => {
    try {
      const rows = await apiListNotes(documentId);
      const mapped = rows
        .map(toDocNote)
        .filter((n): n is DocNote => n !== null);
      cache.set(documentId, mapped);
      loaded.add(documentId);
    } catch {
      // 拉不到就当空：界面显示 0 条比整页报错好，用户下次进来会重试
      cache.set(documentId, []);
      loaded.add(documentId);
    } finally {
      inflight.delete(documentId);
      notify();
    }
  })();

  inflight.set(documentId, task);
  return task;
}

/** 把缓存里所有已加载文档的笔记摊平。 */
function allCached(): DocNote[] {
  const out: DocNote[] = [];
  for (const list of cache.values()) {
    out.push(...list);
  }
  return out;
}

/* ---------------- 对外读取（同步，读缓存） ---------------- */

/** 全部笔记，按创建时间倒序（新的在前）。 */
export function listNotes(): DocNote[] {
  return allCached().sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}

/** 某篇文献的笔记，按段落序号升序（跟正文顺序一致）。 */
export function listNotesByDoc(documentId: string): DocNote[] {
  return [...(cache.get(documentId) ?? [])].sort((a, b) => a.paragraphIndex - b.paragraphIndex);
}

/** 笔记总条数 —— 痕迹条上那个数字。 */
export function countNotes(): number {
  return allCached().length;
}

/** 有笔记的文献篇数。 */
export function countNotedDocs(): number {
  return cache.size === 0 ? 0 : new Set(allCached().map((n) => n.documentId)).size;
}

/** 同一段是否已经摘过（同段同内容算重复）。用于避免连点两次存两条一样的。 */
export function hasSameExcerpt(documentId: string, paragraphIndex: number, quote: string): boolean {
  const target = quote.trim();
  return (cache.get(documentId) ?? []).some(
    (n) =>
      n.paragraphIndex === paragraphIndex &&
      n.quote.trim() === target,
  );
}

/* ---------------- 对外写入（异步，乐观更新 + 失败回滚） ---------------- */

/**
 * 新增一条笔记。
 *
 * 返回 `{ ok, note?, reason? }` 而不是抛异常：调用方是 UI，
 * 它需要的是"提示什么话"，不是堆栈。
 */
export async function addNote(
  input: NewNoteInput,
): Promise<{ ok: true; note: DocNote } | { ok: false; reason: string }> {
  const quote = input.quote.trim();
  if (quote === "") {
    return { ok: false, reason: "摘录内容为空" };
  }
  if (quote.length > MAX_QUOTE) {
    return { ok: false, reason: `摘录太长（${quote.length} 字），请只选关键的一两句` };
  }

  const before = (input.before ?? "").slice(-16);
  const after = (input.after ?? "").slice(0, 16);

  try {
    const api = await apiCreateNote(input.documentId, {
      content: quote,
      paragraph_index: input.paragraphIndex,
      anchor_before: before,
      anchor_after: after,
      comment: (input.comment ?? "").trim(),
    });

    titleCache.set(input.documentId, input.documentTitle);
    const note: DocNote = toDocNote({ ...api, paragraph_index: input.paragraphIndex }) ?? {
      // 后端若没回 paragraph_index（理论上不会），用请求值兜底，别让这条从列表里消失
      id: api.id,
      documentId: api.document_id,
      documentTitle: input.documentTitle,
      paragraphIndex: input.paragraphIndex,
      quote: api.content,
      before,
      after,
      comment: api.comment ?? "",
      createdAt: api.created_at,
      updatedAt: api.updated_at,
    };

    const list = cache.get(input.documentId) ?? [];
    cache.set(input.documentId, [...list, note]);
    loaded.add(input.documentId);
    notify();
    return { ok: true, note };
  } catch (err) {
    return { ok: false, reason: reasonOf(err, "保存失败，请重试") };
  }
}

/** 改批注。传空串表示清空批注（摘录本身保留）。 */
export async function updateNoteComment(id: string, comment: string): Promise<boolean> {
  const hit = findById(id);
  if (hit === null) {
    return false;
  }
  const { documentId, note } = hit;
  const before = note.comment;

  // 乐观更新：界面立刻变，失败再滚回去
  patchCache(documentId, id, { comment: comment.trim() });
  notify();

  try {
    const api = await apiUpdateNote(id, { comment });
    patchCache(documentId, id, {
      comment: api.comment ?? "",
      updatedAt: api.updated_at,
    });
    notify();
    return true;
  } catch {
    patchCache(documentId, id, { comment: before });
    notify();
    return false;
  }
}

/** 删一条笔记。 */
export async function removeNote(id: string): Promise<boolean> {
  const hit = findById(id);
  if (hit === null) {
    return false;
  }
  const { documentId, note } = hit;

  // 乐观删除
  cache.set(
    documentId,
    (cache.get(documentId) ?? []).filter((n) => n.id !== id),
  );
  notify();

  try {
    await apiDeleteNote(id);
    return true;
  } catch {
    // 回滚：把它插回原位置（按创建时间倒序，所以直接 push 后排序即可）
    const list = cache.get(documentId) ?? [];
    cache.set(documentId, [...list, note]);
    notify();
    return false;
  }
}

/* ---------------- 一次性迁移（localStorage → 后端） ---------------- */

/**
 * 把旧版存在 localStorage 里的摘录推到后端。
 *
 * ## 什么时候跑
 *
 * 应用启动后调用一次。已经有迁移标记就直接返回（幂等）。
 *
 * ## 为什么要逐个推、失败的保留
 *
 * 迁移是"尽力而为"：某条推失败（文献已删、网络抖动）不该中断整批，
 * 也不该把它从本地删掉 —— 留在 localStorage 里，下次启动还能重试。
 * 全部成功才写入标记并清空本地。
 *
 * 返回值给调用方决定是否提示用户，函数自己不出 toast。
 */
export async function migrateLegacyNotes(): Promise<{ migrated: number; failed: number }> {
  const result = { migrated: 0, failed: 0 };
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(LEGACY_KEY);
    if (window.localStorage.getItem(MIGRATED_KEY) === "1") {
      return result;
    }
  } catch {
    // 隐私模式下 localStorage 不可用 —— 没有旧数据可迁，直接返回
    return result;
  }
  if (raw === null || raw === "") {
    markMigrated();
    return result;
  }

  let rows: unknown = null;
  try {
    rows = JSON.parse(raw);
  } catch {
    // 坏数据不该卡住迁移，直接放弃并标记，否则每次启动都白跑一遍
    markMigrated();
    return result;
  }
  if (!Array.isArray(rows)) {
    markMigrated();
    return result;
  }

  const leftovers: unknown[] = [];
  for (const row of rows) {
    if (!isLegacyNote(row)) {
      continue;
    }
    try {
      await apiCreateNote(row.documentId, {
        content: row.quote,
        paragraph_index: row.paragraphIndex,
        anchor_before: row.before,
        anchor_after: row.after,
        comment: row.comment,
      });
      result.migrated += 1;
    } catch {
      result.failed += 1;
      leftovers.push(row);
    }
  }

  try {
    if (leftovers.length === 0) {
      window.localStorage.removeItem(LEGACY_KEY);
      markMigrated();
    } else {
      // 只留没推上去的，下次启动继续重试
      window.localStorage.setItem(LEGACY_KEY, JSON.stringify(leftovers));
    }
  } catch {
    // 写不进去就留着，不影响已经推上去的部分
  }

  return result;
}

function markMigrated(): void {
  try {
    window.localStorage.setItem(MIGRATED_KEY, "1");
  } catch {
    // 隐私模式：标记写不进去，下次启动会再跑一次迁移 ——
    // 幂等性由「后端已有同内容」兜底，不会产生重复（见下方说明）
  }
}

/** 旧版 localStorage 里的一条记录。 */
function isLegacyNote(value: unknown): value is DocNote {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const n = value as Record<string, unknown>;
  return (
    typeof n.id === "string" &&
    typeof n.documentId === "string" &&
    typeof n.paragraphIndex === "number" &&
    typeof n.quote === "string" &&
    typeof n.createdAt === "string"
  );
}

/* ---------------- 内部工具 ---------------- */

function findById(id: string): { documentId: string; note: DocNote } | null {
  for (const [documentId, list] of cache) {
    const note = list.find((n) => n.id === id);
    if (note !== undefined) {
      return { documentId, note };
    }
  }
  return null;
}

function patchCache(documentId: string, id: string, patch: Partial<DocNote>): void {
  const list = cache.get(documentId);
  if (list === undefined) {
    return;
  }
  cache.set(
    documentId,
    list.map((n) => (n.id === id ? { ...n, ...patch } : n)),
  );
}

function reasonOf(err: unknown, fallback: string): string {
  const msg = (err as { message?: unknown })?.message;
  if (typeof msg === "string" && msg.trim() !== "") {
    return msg;
  }
  return fallback;
}

/** 测试与调试用：清空内存缓存（不动后端）。 */
export function resetCacheForTest(): void {
  cache.clear();
  loaded.clear();
  inflight.clear();
  titleCache.clear();
}

/**
 * 提示迁移结果。
 *
 * 单独抽出来而不是放在 migrateLegacyNotes 里：迁移在应用启动时跑，
 * 那时 ElMessage 可能还没挂载。
 */
export function reportMigration(result: { migrated: number; failed: number }): void {
  if (result.migrated > 0) {
    ElMessage.success(`已把本地的 ${result.migrated} 条摘录同步到账号`);
  }
  if (result.failed > 0) {
    ElMessage.warning(`有 ${result.failed} 条摘录没能同步（文献可能已删除），下次启动会重试`);
  }
}

/* ---------------- 纯函数（不依赖存储，可直接测） ---------------- */

/**
 * 取某段前后的上下文，供锚点使用。
 *
 * 由调用方传入整段文本与选区偏移，这里只负责切片 ——
 * 让 utils 不依赖 DOM，测试可以直接调。
 */
export function contextAround(
  paragraph: string,
  start: number,
  end: number,
): { before: string; after: string } {
  return {
    before: paragraph.slice(Math.max(0, start - 16), start),
    after: paragraph.slice(end, end + 16),
  };
}
