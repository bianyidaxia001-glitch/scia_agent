/**
 * 论文段级快照：让「这段我改了三遍」看得见，也退得回去。
 *
 * ## 为什么只做段级、只留 3 条
 *
 * 全文 diff 引擎（行级 LCS + 三栏合并）是另一个量级的工作，而且学生真正会用的
 * 场景只有两个：「刚才那版更好，退回去」「导师问这段改了什么，我指给他看」。
 * 这两件事都不需要全文 diff —— 同一章相邻两三版并排看就够了。
 *
 * 只留 3 条也是同一个判断：留太多会变成"版本管理"，学生要开始给版本起名字，
 * 那就不是帮他了。
 *
 * ## 为什么存本地
 *
 * 服务端 `paper_sections` 已有 `revision`，但只保留最新内容，没有历史表。
 * 为「看两版差异」加一张表 + 迁移 + 清理策略，收益不及成本；
 * 而稿子本来就在自己电脑上改。真要多端同步，把读写换成接口即可。
 */

export type SnapshotReason = "save" | "generate" | "restore";

export interface SectionSnapshot {
  id: string;
  /** 记录时间（ISO） */
  at: string;
  content: string;
  chars: number;
  /** 这次快照是在什么动作之前拍的 */
  reason: SnapshotReason;
  /** 拍快照时该章节的服务端版本号，界面上跟「第 N 版」对得上 */
  revision: number;
}

/** 每章最多留 3 条：够对比「上一版 / 上上版」，再多就变成版本管理 */
export const MAX_SNAPSHOTS = 3;

export const SNAPSHOT_KEY = "scia_paper_snapshots_v1";

const REASON_LABELS: Record<SnapshotReason, string> = {
  save: "保存前",
  generate: "生成覆盖前",
  restore: "恢复前",
};

export function reasonLabel(reason: SnapshotReason): string {
  return REASON_LABELS[reason] ?? reason;
}

type Store = Record<string, SectionSnapshot[]>;

function isSnapshot(value: unknown): value is SectionSnapshot {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.id === "string" &&
    typeof v.at === "string" &&
    typeof v.content === "string" &&
    typeof v.reason === "string" &&
    (v.reason === "save" || v.reason === "generate" || v.reason === "restore")
  );
}

function readStore(): Store {
  try {
    const raw = window.localStorage.getItem(SNAPSHOT_KEY);
    if (raw === null || raw === "") return {};
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return {};
    return parsed as Store;
  } catch {
    // 存储被禁 / JSON 坏了：当成没有历史，不打断编辑
    return {};
  }
}

function writeStore(store: Store): boolean {
  try {
    window.localStorage.setItem(SNAPSHOT_KEY, JSON.stringify(store));
    return true;
  } catch {
    return false;
  }
}

/** 某章的快照，最新在前。坏数据在这里被过滤掉，界面不会渲染出 undefined。 */
export function listSnapshots(sectionId: string): SectionSnapshot[] {
  if (sectionId === "") return [];
  const list = readStore()[sectionId];
  if (!Array.isArray(list)) return [];
  return list
    .filter(isSnapshot)
    .slice()
    .sort((a, b) => b.at.localeCompare(a.at))
    .slice(0, MAX_SNAPSHOTS);
}

/**
 * 拍一张快照。返回该章最新的快照列表。
 *
 * 两种情况静默跳过（都不是错误）：
 * - 内容是空的：空白章没有"上一版"可言，存下来只会把真的那几条挤掉；
 * - 与最新一条完全相同：反复点保存不该产生三条一样的记录。
 */
export function pushSnapshot(
  sectionId: string,
  input: { content: string; reason: SnapshotReason; revision: number },
): SectionSnapshot[] {
  if (sectionId === "" || input.content.trim() === "") {
    return listSnapshots(sectionId);
  }

  const store = readStore();
  const existing = Array.isArray(store[sectionId]) ? store[sectionId].filter(isSnapshot) : [];
  const newest = existing.slice().sort((a, b) => b.at.localeCompare(a.at))[0];

  if (newest !== undefined && newest.content === input.content) {
    return listSnapshots(sectionId);
  }

  const snapshot: SectionSnapshot = {
    id: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
    at: new Date().toISOString(),
    content: input.content,
    chars: input.content.length,
    reason: input.reason,
    revision: input.revision,
  };

  store[sectionId] = [snapshot, ...existing]
    .sort((a, b) => b.at.localeCompare(a.at))
    .slice(0, MAX_SNAPSHOTS);
  writeStore(store);

  return listSnapshots(sectionId);
}

/** 删掉某一条（学生自己判断这条没价值时用） */
export function removeSnapshot(sectionId: string, snapshotId: string): SectionSnapshot[] {
  const store = readStore();
  const list = Array.isArray(store[sectionId]) ? store[sectionId].filter(isSnapshot) : [];
  store[sectionId] = list.filter((item) => item.id !== snapshotId);
  writeStore(store);
  return listSnapshots(sectionId);
}

export function clearSection(sectionId: string): void {
  const store = readStore();
  delete store[sectionId];
  writeStore(store);
}

/** 两版之间的字数变化，给对比框里那行「1,240 → 1,180 字」用。 */
export function charsDelta(from: string, to: string): string {
  const a = from.trim().length;
  const b = to.trim().length;
  const diff = b - a;
  if (diff === 0) return `字数相同（${b} 字）`;
  return `${a} → ${b} 字（${diff > 0 ? "+" : ""}${diff}）`;
}
