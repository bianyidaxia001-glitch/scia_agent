/**
 * 科研绘图的撤销 / 重做（2026-11-22 从 `FigureView.vue` 拆出）。
 *
 * 覆盖**完整可撤销状态**：编辑态（单柱改色 / 图例位置 / 数据 / 合并栈）
 * + 图型 + 样式 + 标注（B5-16）。
 *
 * 原先只记编辑态，理由是「用户想撤的是手抖点错的那根柱子，不是字号」。
 * 实测这个判断错了两处：**切错图型**撤不回来（bar→line 后没反应，
 * 中间改过数据就再也回不到原样）、**删错标注**撤不回来（只能重画）。
 *
 * ## 样式进历史后，滑块必须「拖完才提交」
 *
 * 否则拖一次字号产生二十条历史，把真正想撤的那一步挤出去。
 * 所以样式面板的滑块全部走 `@change`（松手时触发）而不是 `v-model` 的 input。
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
  type AnnotationSnapshot,
  type BarOverrides,
  type FigureSnapshot,
  type FigureStyleSnapshot,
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
  /* ---- B5-16 新增：图型 / 样式 / 标注 ---- */
  kind: Ref<string>;
  style: Ref<FigureStyleSnapshot>;
  annotations: Ref<AnnotationSnapshot[]>;
}

export function useFigureHistory(state: FigureHistoryState) {
  const { barOverrides, legendFree, rows, series, merges, pickedBar, kind, style, annotations } =
    state;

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
      kind: kind.value,
      style: { ...style.value },
      annotations: annotations.value.map((item) => ({ ...item })),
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
    kind.value = copy.kind;
    style.value = { ...copy.style };
    annotations.value = copy.annotations as typeof annotations.value;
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
