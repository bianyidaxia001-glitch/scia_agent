/**
 * 科研绘图的撤销 / 重做（2026-11-22 从 `FigureView.vue` 拆出）。
 *
 * 只覆盖「编辑态」：单柱改色、图例位置、数据表与合并栈。
 * 标题/字号/配色这些**不进历史** —— 它们改一次就看得见，用户按 Ctrl+Z
 * 想撤的通常是「刚才手抖点错的那根柱子」，不是「把字号从 16 改回 15」。
 *
 * ## `undoRedoState` 为什么要单独一个 ref
 *
 * `EditHistory` 是普通类（不是 reactive），`canUndo` / `canRedo` 是 getter，
 * 模板读不到变化。用一个显式 ref 同步，按钮的 disabled 才会跟着更新。
 *
 * **这个 ref 必须定义在 commitEdit 之前**：commitEdit 里读它，而 `const` 有 TDZ ——
 * 定义在后会在第一次编辑时抛 `Cannot access before initialization`，
 * 且 vue-tsc 查不出来（标注层那次已经踩过一次，页面直接白了一半）。
 */
import { ref, type Ref } from "vue";

import type { DataRow, SeriesCfg } from "@/types/figure";
import {
  cloneSnapshot,
  EditHistory,
  type BarOverrides,
  type FigureSnapshot,
  type LegendPos as LegendFreePos,
  type MergeRecord,
} from "@/utils/figureEdit";

export interface FigureHistoryState {
  barOverrides: Ref<BarOverrides>;
  legendFree: Ref<LegendFreePos | null>;
  rows: Ref<DataRow[]>;
  series: Ref<SeriesCfg[]>;
  merges: Ref<MergeRecord[]>;
  /** 当前选中的柱子（恢复快照后要清空，否则会指向已不存在的柱子） */
  pickedBar: Ref<{ series: number; data: number } | null>;
}

export function useFigureHistory(state: FigureHistoryState) {
  const { barOverrides, legendFree, rows, series, merges, pickedBar } = state;

  const history = new EditHistory();

  const undoRedoState = ref<{ undo: boolean; redo: boolean }>({ undo: false, redo: false });

  

  function currentSnapshot(): FigureSnapshot {
    return {
      barOverrides: { ...barOverrides.value },
      legendFree: legendFree.value === null ? null : { ...legendFree.value },
      // 数据与合并栈进快照：合并改的是数据表，不存就撤不回来
      rows: rows.value.map((row) => ({ ...row })),
      series: series.value.map((item) => ({ ...item })),
      merges: merges.value.map((record) => ({ ...record })),
    };
  }

  /** 把编辑态推入历史。所有改动编辑态的地方都要调它。 */
  function commitEdit(): void {
    history.push(currentSnapshot());
    undoRedoState.value = { undo: history.canUndo, redo: history.canRedo };
  }

  function applySnapshot(snapshot: FigureSnapshot): void {
    const copy = cloneSnapshot(snapshot);
    barOverrides.value = copy.barOverrides;
    legendFree.value = copy.legendFree;
    rows.value = copy.rows;
    series.value = copy.series;
    merges.value = copy.merges;
    pickedBar.value = null;
  }

  function undoEdit(): void {
    const back = history.undo();
    if (back === null) {
      return;
    }
    applySnapshot(back);
    undoRedoState.value = { undo: history.canUndo, redo: history.canRedo };
  }

  function redoEdit(): void {
    const next = history.redo();
    if (next === null) {
      return;
    }
    applySnapshot(next);
    undoRedoState.value = { undo: history.canUndo, redo: history.canRedo };
  }
  return {
    undoRedoState,
    commitEdit,
    undoEdit,
    redoEdit,
    /** 历史栈要有一个起点，否则第一次编辑后 canUndo 是 false（撤销不了）。
        父组件的 onMounted 与「读草稿」之后都要调它。 */
    resetHistory: (): void => {
      history.reset(currentSnapshot());
      undoRedoState.value = { undo: false, redo: false };
    },
    /** 清空历史（「重置」时用：旧状态全作废，从默认图重新开始记）。 */
    clearHistory: (): void => {
      history.clear();
      undoRedoState.value = { undo: false, redo: false };
    },
  };
}
