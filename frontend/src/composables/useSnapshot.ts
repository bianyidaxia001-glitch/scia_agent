/**
 * 论文的段级快照（2026-11-22 从 `PaperView.vue` 拆出）。
 *
 * 存**本机**（`utils/paperSnapshot` 走 localStorage），不占服务端。
 * 用途是「并排看两版」，不是版本控制 —— 方案里明确不做全文 diff 引擎。
 *
 * 两条约定，与「改写选中段落」一致：
 * 1. 载入某一版**只改编辑器**，不写服务端 —— 用户还得点「保存」
 * 2. 载入前先把当前内容拍一张，否则「恢复错了」无法回退
 */
import { ElMessage } from "element-plus";
import { computed, ref, type ComputedRef, type Ref } from "vue";

import type { PaperSection } from "@/types/research";
import {
  charsDelta,
  listSnapshots,
  pushSnapshot,
  removeSnapshot,
  type SectionSnapshot,
} from "@/utils/paperSnapshot";
import { parseApiTime } from "@/utils/format";

export interface SnapshotOptions {
  activeSection: ComputedRef<PaperSection | null>;
  editorContent: Ref<string>;
  /** 载入某一版后要标脏（内容与已存版本不同） */
  editorDirty: Ref<boolean>;
}

export function useSnapshot(opts: SnapshotOptions) {
  const { activeSection, editorContent, editorDirty } = opts;

  const snapshots = ref<SectionSnapshot[]>([]);
  const historyOpen = ref(false);
  const snapshotPick = ref<SectionSnapshot | null>(null);

  function refreshSnapshots(): void {
    const id = activeSection.value?.id ?? "";
    snapshots.value = id === "" ? [] : listSnapshots(id);
    snapshotPick.value = snapshots.value[0] ?? null;
  }

  /** 拍一张再继续 —— 调用处紧跟真正的写操作 */
  function takeSnapshot(reason: "save" | "generate" | "restore"): void {
    const section = activeSection.value;
    if (!section) return;
    snapshots.value = pushSnapshot(section.id, {
      content: section.content,
      reason,
      revision: section.revision,
    });
    snapshotPick.value = snapshots.value[0] ?? null;
  }

  function openHistory(): void {
    refreshSnapshots();
    snapshotPick.value = snapshots.value[0] ?? null;
    historyOpen.value = true;
  }

  /** 载入某一版到编辑区：只改编辑器，不写服务端 —— 与「改写选中」的约定一致 */
  function restoreSnapshot(): void {
    const snap = snapshotPick.value;
    if (snap === null) return;
    // 先把当前内容拍下来，否则「恢复错了」无法回退
    takeSnapshot("restore");
    editorContent.value = snap.content;
    editorDirty.value = true;
    historyOpen.value = false;
    ElMessage.success("已载入这一版，点「保存」后才会写入");
  }

  function dropSnapshot(): void {
    const snap = snapshotPick.value;
    const section = activeSection.value;
    if (snap === null || !section) return;
    snapshots.value = removeSnapshot(section.id, snap.id);
    snapshotPick.value = snapshots.value[0] ?? null;
  }

  /** 对比框里那行「1200 → 900 字」 */
  const historyDelta = computed<string>(() =>
    snapshotPick.value === null ? "" : charsDelta(snapshotPick.value.content, editorContent.value),
  );

  /** 快照时间显示成「11-17 15:20」 */
  function snapshotTime(iso: string): string {
    const date = parseApiTime(iso);
    if (Number.isNaN(date.getTime())) return "";
    const pad = (n: number): string => String(n).padStart(2, "0");
    return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
      date.getMinutes(),
    )}`;
  }
  return {
    snapshots,
    historyOpen,
    snapshotPick,
    refreshSnapshots,
    takeSnapshot,
    openHistory,
    restoreSnapshot,
    dropSnapshot,
    historyDelta,
    snapshotTime,
  };
}
