<script setup lang="ts">
/**
 * Word 式顶部格式条（W2-3，2026-12-20 从 `PaperView.vue` 抽出）。
 *
 * ## 为什么抽出来
 *
 * 论文页（W2-1）与综述页（W2-3）要求「同一套交互」：同一排按钮、同样的分组、
 * 同样的高亮口径。模板若各写一份，改一处忘另一处 —— 两份界面会悄悄分叉。
 *
 * ## 它只做三件事
 *
 * 1. 画按钮（段落样式 / B I U / 列表 / 插入 / 表格行列 / 插入引用 / 撤销重做）；
 * 2. 按 `state`（编辑器每次事务后发来的快照）高亮 `is-active`；
 * 3. 点按钮 → `emit("command", 命令名)`，把「做什么」交给父组件去调编辑器。
 *
 * **不碰编辑器实例**：父组件拿命令名去调 `editorRef` 上 expose 的方法。
 *
 * ## `extras` 为什么存在
 *
 * 论文页有图库（插图）、公式对话框、交叉引用（引用图表）；综述页只有纯文字，
 * 没有这三样。`extras=false` 时不渲染这三个按钮 —— 而不是渲染成禁用态：
 * 一排永远点不动的按钮只会让用户反复去试。
 */
import { BLOCK_OPTIONS, blockCommand, isBlockActive } from "@/utils/editorFormat";
import type { EditorFormatState, FormatBarCitation, FormatCommand } from "@/utils/editorFormat";

withDefaults(
  defineProps<{
    /** 编辑器状态快照（高亮靠它） */
    state: EditorFormatState;
    /** 「插入引用 ▾」下拉的条目；空数组时显示 `citeEmptyText` */
    citations?: FormatBarCitation[];
    citeEmptyText?: string;
    /** 是否显示「插图 / 公式 / 引用图表」（论文页 true；综述页 false） */
    extras?: boolean;
  }>(),
  {
    citations: () => [],
    citeEmptyText: "还没有可插入的引用",
    extras: false,
  },
);

const emit = defineEmits<{
  (e: "command", cmd: FormatCommand): void;
  /** 选了「插入引用」下拉里的某一项；`id` 是传进来的 `FormatBarCitation.id` */
  (e: "cite", id: string): void;
}>();
</script>

<template>
  <div class="paper-formatbar" role="toolbar" aria-label="正文格式">
    <!-- 段落样式：正文 / H1 / H2 / H3 -->
    <div class="paper-formatbar__group" role="group" aria-label="段落样式">
      <button
        v-for="item in BLOCK_OPTIONS"
        :key="item.level"
        type="button"
        class="paper-formatbar__btn paper-formatbar__btn--block"
        :class="{ 'is-active': isBlockActive(state, item.level) }"
        :aria-pressed="isBlockActive(state, item.level)"
        :title="item.level === 0 ? '正文（取消标题）' : `${item.label} 标题`"
        @click="emit('command', blockCommand(item.level))"
      >
        {{ item.label }}
      </button>
    </div>

    <span class="paper-formatbar__sep" aria-hidden="true" />

    <div class="paper-formatbar__group" role="group" aria-label="字符格式">
      <button
        type="button"
        class="paper-formatbar__btn"
        :class="{ 'is-active': state.bold }"
        :aria-pressed="state.bold"
        title="加粗 (Ctrl+B)"
        @click="emit('command', 'bold')"
      >
        <strong>B</strong>
      </button>
      <button
        type="button"
        class="paper-formatbar__btn"
        :class="{ 'is-active': state.italic }"
        :aria-pressed="state.italic"
        title="斜体 (Ctrl+I)"
        @click="emit('command', 'italic')"
      >
        <em>I</em>
      </button>
      <button
        type="button"
        class="paper-formatbar__btn"
        :class="{ 'is-active': state.underline }"
        :aria-pressed="state.underline"
        title="下划线 (Ctrl+U)"
        @click="emit('command', 'underline')"
      >
        <u>U</u>
      </button>
    </div>

    <span class="paper-formatbar__sep" aria-hidden="true" />

    <div class="paper-formatbar__group" role="group" aria-label="列表与引用">
      <button
        type="button"
        class="paper-formatbar__btn"
        :class="{ 'is-active': state.bulletList }"
        :aria-pressed="state.bulletList"
        title="无序列表"
        @click="emit('command', 'bulletList')"
      >
        • 列表
      </button>
      <button
        type="button"
        class="paper-formatbar__btn"
        :class="{ 'is-active': state.orderedList }"
        :aria-pressed="state.orderedList"
        title="有序列表"
        @click="emit('command', 'orderedList')"
      >
        1. 列表
      </button>
      <button
        type="button"
        class="paper-formatbar__btn"
        :class="{ 'is-active': state.blockquote }"
        :aria-pressed="state.blockquote"
        title="引用块"
        @click="emit('command', 'blockquote')"
      >
        引用
      </button>
    </div>

    <span class="paper-formatbar__sep" aria-hidden="true" />

    <div class="paper-formatbar__group" role="group" aria-label="插入">
      <button
        type="button"
        class="paper-formatbar__btn"
        title="插入 3×3 表格（带表头）"
        @click="emit('command', 'table')"
      >
        表格
      </button>
      <template v-if="extras">
        <button
          type="button"
          class="paper-formatbar__btn"
          title="插入图库里的图"
          @click="emit('command', 'figure')"
        >
          插图
        </button>
        <button
          type="button"
          class="paper-formatbar__btn"
          title="插入公式（LaTeX 源码）"
          @click="emit('command', 'math')"
        >
          公式
        </button>
        <button
          type="button"
          class="paper-formatbar__btn"
          title="插入交叉引用（图 / 表 / 公式）"
          @click="emit('command', 'xref')"
        >
          引用图表
        </button>
      </template>
    </div>

    <template v-if="state.inTable">
      <span class="paper-formatbar__sep" aria-hidden="true" />
      <div class="paper-formatbar__group" role="group" aria-label="表格行列">
        <button type="button" class="paper-formatbar__btn" title="在下方加一行" @click="emit('command', 'addRow')">＋行</button>
        <button type="button" class="paper-formatbar__btn" title="在右侧加一列" @click="emit('command', 'addColumn')">＋列</button>
        <button type="button" class="paper-formatbar__btn" title="删除当前行" @click="emit('command', 'deleteRow')">－行</button>
        <button type="button" class="paper-formatbar__btn" title="删除当前列" @click="emit('command', 'deleteColumn')">－列</button>
        <button type="button" class="paper-formatbar__btn" title="删除整个表格" @click="emit('command', 'deleteTable')">删表</button>
      </div>
    </template>

    <span class="paper-formatbar__sep" aria-hidden="true" />

    <!-- 插入引用（Word 的「插入引文」）：下拉列可插的引用，点一条把编号插到光标处 -->
    <el-dropdown trigger="click" @command="(cmd: string) => emit('cite', cmd)">
      <button
        type="button"
        class="paper-formatbar__btn paper-formatbar__btn--cite"
        title="把引用插到光标处"
      >
        插入引用 ▾
      </button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item
            v-for="item in citations ?? []"
            :key="item.id"
            :command="item.id"
          >
            {{ item.label }}
          </el-dropdown-item>
          <el-dropdown-item v-if="(citations ?? []).length === 0" disabled>
            {{ citeEmptyText }}
          </el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>

    <span class="paper-formatbar__spacer" />

    <div class="paper-formatbar__group" role="group" aria-label="撤销重做">
      <button
        type="button"
        class="paper-formatbar__btn"
        :disabled="!state.canUndo"
        title="撤销 (Ctrl+Z)"
        @click="emit('command', 'undo')"
      >
        撤销
      </button>
      <button
        type="button"
        class="paper-formatbar__btn"
        :disabled="!state.canRedo"
        title="重做 (Ctrl+Shift+Z)"
        @click="emit('command', 'redo')"
      >
        重做
      </button>
    </div>
  </div>
</template>

<style scoped>
/* ---- 顶部格式条（W2-1 起 · 2026-12-20 随组件从 paper-view.css 搬进来） ---- */
.paper-formatbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  row-gap: 4px;
  flex: 0 0 auto;
  padding: 5px 12px;
  border-bottom: 1px solid var(--rule);
  background: var(--paper-0);
}

.paper-formatbar__group {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.paper-formatbar__btn {
  height: 26px;
  min-width: 26px;
  padding: 0 7px;
  border: 1px solid transparent;
  border-radius: 3px;
  background: transparent;
  font-family: inherit;
  /* 11.5 而不是 12：`verify:fontsize` 的允许集是 11 / 11.5 / 13.5 / 17 / 30
     （门禁虽已退出 check-all，但手动跑仍是绿的 —— 不留一处违规） */
  font-size: 11.5px;
  line-height: 1;
  color: var(--ink-600);
  cursor: pointer;
  white-space: nowrap;
}

.paper-formatbar__btn:hover:not(:disabled) {
  background: var(--hover-wash);
  color: var(--ink-900);
}

.paper-formatbar__btn.is-active {
  background: var(--paper-2);
  border-color: var(--rule);
  color: var(--ink-900);
  font-weight: 600;
}

.paper-formatbar__btn:disabled {
  color: var(--ink-400);
  cursor: not-allowed;
}

.paper-formatbar__sep {
  width: 1px;
  height: 16px;
  margin: 0 5px;
  background: var(--rule);
  flex: 0 0 auto;
}

.paper-formatbar__spacer {
  flex: 1 1 auto;
}
</style>
