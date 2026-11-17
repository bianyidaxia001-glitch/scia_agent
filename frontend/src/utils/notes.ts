/**
 * 文献摘录与笔记的本地存储层。
 *
 * ## 为什么先存 localStorage，不直接建表
 *
 * 方案定的是「先跑通界面，后端迁移排 P1 之前」。理由很硬：这条链路
 * （选中 → 摘录 → 批注 → 引用池）真正的难点在前端交互与锚点失效，
 * 不在建表。表建好了但交互不对，改起来更贵。
 *
 * ## 锚点为什么存三个字段
 *
 * 只存段落序号是不够的：文献重新解析、PDF 换版、段落合并之后，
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

/** 一条文献摘录 + 批注。 */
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

/** 新建笔记时前端要提供的字段（id / 时间戳由这里补）。 */
export interface NewNoteInput {
  documentId: string;
  documentTitle: string;
  paragraphIndex: number;
  quote: string;
  before?: string;
  after?: string;
  comment?: string;
}

/** 本地存储的键。带版本号：结构变了就换 key，老数据自然失效而不是报错。 */
const STORAGE_KEY = "scia_doc_notes_v1";

/**
 * 单条摘录上限。
 *
 * 2000 字约等于一段长段落。限制的理由不是存储（5MB 能存几万条），
 * 而是**摘录太长就变成复制全文**，那和"读到什么记下来"是两件事。
 */
const MAX_QUOTE = 2000;

/** 总条数上限。到顶后拒绝新增并提示清理，不让 localStorage 静默爆掉。 */
const MAX_NOTES = 500;

/* ---------------- 订阅 ----------------
 *
 * localStorage 本身不响应式。组件要"记完一条，痕迹条数字立刻 +1"，
 * 就得有个变更通知。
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

/* ---------------- 读写 ---------------- */

function readAll(): DocNote[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === null || raw === "") {
      return [];
    }
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      return [];
    }
    // 逐条校验：旧版本或手工改坏的数据不该让整个列表崩掉
    return parsed.filter(isNote);
  } catch {
    // 存储被禁用（隐私模式）或 JSON 损坏 —— 都按空处理，不打断页面
    return [];
  }
}

function isNote(value: unknown): value is DocNote {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const n = value as Record<string, unknown>;
  return (
    typeof n.id === "string" &&
    typeof n.documentId === "string" &&
    typeof n.documentTitle === "string" &&
    typeof n.paragraphIndex === "number" &&
    typeof n.quote === "string" &&
    typeof n.createdAt === "string"
  );
}

function writeAll(notes: DocNote[]): boolean {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(notes));
    notify();
    return true;
  } catch {
    // 配额满 / 隐私模式。调用方负责提示用户
    return false;
  }
}

/** 生成 id。不用 crypto.randomUUID 是为了兼容旧 WebView。 */
function nextId(): string {
  return `n${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

/* ---------------- 对外接口 ---------------- */

/** 全部笔记，按创建时间倒序（新的在前）。 */
export function listNotes(): DocNote[] {
  return readAll().sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}

/** 某篇文献的笔记，按段落序号升序（跟正文顺序一致）。 */
export function listNotesByDoc(documentId: string): DocNote[] {
  return readAll()
    .filter((n) => n.documentId === documentId)
    .sort((a, b) => a.paragraphIndex - b.paragraphIndex);
}

/** 笔记总条数 —— 痕迹条上那个数字。 */
export function countNotes(): number {
  return readAll().length;
}

/** 有笔记的文献篇数。 */
export function countNotedDocs(): number {
  return new Set(readAll().map((n) => n.documentId)).size;
}

/**
 * 新增一条笔记。
 *
 * 返回 `{ ok, note?, reason? }` 而不是抛异常：调用方是 UI，
 * 它需要的是"提示什么话"，不是堆栈。
 */
export function addNote(
  input: NewNoteInput,
): { ok: true; note: DocNote } | { ok: false; reason: string } {
  const quote = input.quote.trim();
  if (quote === "") {
    return { ok: false, reason: "摘录内容为空" };
  }
  if (quote.length > MAX_QUOTE) {
    return { ok: false, reason: `摘录太长（${quote.length} 字），请只选关键的一两句` };
  }

  const all = readAll();
  if (all.length >= MAX_NOTES) {
    return { ok: false, reason: `笔记已达 ${MAX_NOTES} 条上限，请先清理一些` };
  }

  const now = new Date().toISOString();
  const note: DocNote = {
    id: nextId(),
    documentId: input.documentId,
    documentTitle: input.documentTitle,
    paragraphIndex: input.paragraphIndex,
    quote,
    before: (input.before ?? "").slice(-16),
    after: (input.after ?? "").slice(0, 16),
    comment: (input.comment ?? "").trim(),
    createdAt: now,
    updatedAt: now,
  };

  if (!writeAll([note, ...all])) {
    return { ok: false, reason: "本地存储写入失败，可能是浏览器空间不足" };
  }
  return { ok: true, note };
}

/** 改批注。传空串表示清空批注（摘录本身保留）。 */
export function updateNoteComment(id: string, comment: string): boolean {
  const all = readAll();
  const hit = all.find((n) => n.id === id);
  if (hit === undefined) {
    return false;
  }
  hit.comment = comment.trim();
  hit.updatedAt = new Date().toISOString();
  return writeAll(all);
}

/** 删一条笔记。 */
export function removeNote(id: string): boolean {
  const all = readAll();
  const next = all.filter((n) => n.id !== id);
  if (next.length === all.length) {
    return false;
  }
  return writeAll(next);
}

/** 清空全部笔记 —— 只给"设置"或调试用，界面上不暴露单按钮。 */
export function clearNotes(): boolean {
  return writeAll([]);
}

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

/** 同一段是否已经摘过（同段同内容算重复）。用于避免连点两次存两条一样的。 */
export function hasSameExcerpt(documentId: string, paragraphIndex: number, quote: string): boolean {
  const target = quote.trim();
  return readAll().some(
    (n) =>
      n.documentId === documentId &&
      n.paragraphIndex === paragraphIndex &&
      n.quote.trim() === target,
  );
}
