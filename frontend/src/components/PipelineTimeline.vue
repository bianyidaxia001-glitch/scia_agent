<script setup lang="ts">
/**
 * 八段科研流程时间轴（P5-㉖）。
 *
 * ## 为什么要把 8 个点换成带标签的段
 *
 * 上一版是 24px 的 8 个圆点，靠 tooltip 给名字。问题很具体：
 * 新用户看到 8 个点，不知道每个点是什么，也不知道自己在哪一段 ——
 * 得逐个 hover 才拼得出一张图。而这条流水线正是产品最值钱的东西，
 * 用 8 个无名点表示，等于把它藏起来了。
 *
 * 换成带标签的横条后：「找文献→选题→读文献→IDR→实验→写作→投稿→成果」
 * 一眼看完，每段都能点。代价是高度从 24px 涨到 40px —— 见下面的高度约束。
 *
 * ## 高度是硬约束，不是审美
 *
 * 首页是 B 档页面（**不许出现页面滚动条**），而 1440×900 下首屏原本
 * 刚好装满（实测 mainOver = 0）。所以这条时间轴每多 1px 都要从别处还回来。
 * `--pipeline-h` 刻意做成变量，就是为了调高度时不改结构。
 *
 * ## 为什么徽标只挂在两段
 *
 * 「待办」必须是**有对象、能点开处理**的积压（草稿论文 / 在审投稿）。
 * 其他段没有"积压"这个概念 —— 硬给它们挂个数字，会变成催进度，
 * 而产品明确不催（见 seedStage.ts 的注释）。所以 `badge` 传 0 就不渲染。
 */
import { computed } from "vue";

/* 类型与状态推导都从 `utils/pipeline.ts` 来 —— **这里不再自己定义一份**。
 * 两份定义会漂移，而且漂移的表现是"父组件算出的 state 组件不认"，
 * 类型检查未必报错（结构兼容时），只在配色上错得很隐蔽。 */
import type { PipelineStage } from "@/utils/pipeline";

const props = withDefaults(
  defineProps<{
    stages: PipelineStage[];
    /** 紧凑模式：只显示标签不显示序号（用于宽度吃紧的容器） */
    compact?: boolean;
    /**
     * 只读：不渲染成按钮、不可点。
     *
     * 导师端用它。导师看的是**学生的**流程，点某一段没有可去的地方 ——
     * 权限模型只给导师"统计 + 标题"，不给学生正文（见 mentor_view.py 的
     * 模块注释）。做成可点会让导师点进 403 或空页面，
     * **有明确去向才做成按钮**，否则是不可点的一行。
     */
    readonly?: boolean;
  }>(),
  { compact: false, readonly: false },
);

const emit = defineEmits<{ go: [to: string] }>();

/** 已完成几段 —— 只用于顶部的「第 N 步」那句，不做百分比（百分比会被读成考核） */
const doneCount = computed<number>(() => props.stages.filter((s) => s.state === "done").length);

/**
 * 当前段下标。**-1 表示没有当前段**（全部已完成）。
 *
 * 原来 `idx === -1` 时回退到最后一段，本意是"全完成时停在最后一步"，
 * 但那会让顶部写「第 8/8 步：成果」的同时样式上把第 8 段当 current ——
 * 而实际它已经是 done。全完成由 `allDone` 单独表达（文案换成「八步已走完」），
 * 这里保持 -1 才能真正区分"停在最后一步"和"已经走完"。
 */
const currentIndex = computed<number>(
  () => props.stages.findIndex((s) => s.state === "current"),
);

const currentLabel = computed<string>(() => props.stages[currentIndex.value]?.label ?? "");

const allDone = computed<boolean>(
  () => props.stages.length > 0 && props.stages.every((s) => s.state === "done"),
);

function stageAria(stage: PipelineStage, index: number): string {
  const parts = [`第 ${index + 1} 步 ${stage.label}`];
  if (stage.state === "done") parts.push("已完成");
  else if (stage.state === "current") parts.push("当前所在");
  else parts.push("未开始");
  if (stage.badge && stage.badge > 0) {
    parts.push(stage.badgeHint || `${stage.badge} 项待处理`);
  }
  return parts.join("，");
}
</script>

<template>
  <nav class="pipeline" :class="{ 'pipeline--compact': compact }" aria-label="科研流程">
    <p class="pipeline__lead">
      <template v-if="allDone">八步都走完了，从任一环节继续推进</template>
      <template v-else>
        <template v-if="currentIndex >= 0">
          第 <strong>{{ currentIndex + 1 }}</strong> / {{ stages.length }} 步：{{ currentLabel }}
        </template>
        <template v-else>
          八步都有记录，按需继续补齐
        </template>
        <span class="pipeline__done-note">· 已完成 {{ doneCount }} 步</span>
      </template>
    </p>

    <ol class="pipeline__track">
      <li v-for="(stage, index) in stages" :key="stage.key" class="pipeline__item">
        <component
          :is="readonly ? 'div' : 'button'"
          :type="readonly ? undefined : 'button'"
          class="pipeline__seg"
          :class="[
            `pipeline__seg--${stage.state}`,
            { 'pipeline__seg--badged': (stage.badge ?? 0) > 0 },
            { 'pipeline__seg--static': readonly },
          ]"
          :aria-current="stage.state === 'current' ? 'step' : undefined"
          :aria-label="stageAria(stage, index)"
          :title="stageAria(stage, index)"
          @click="readonly ? undefined : emit('go', stage.to)"
        >
          <span class="pipeline__dot" aria-hidden="true" />
          <span class="pipeline__label">{{ stage.label }}</span>
          <span v-if="(stage.badge ?? 0) > 0" class="pipeline__badge" aria-hidden="true">
            {{ stage.badge }}
          </span>
        </component>
      </li>
    </ol>
  </nav>
</template>

<style scoped>
/* 高度集中在这里：首页首屏没有富余，调高度只改这一个值。 */
.pipeline {
  --pipeline-h: 40px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.pipeline__lead {
  margin: 0;
  font-size: 12px;
  line-height: 1.2;
  color: var(--scia-text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.pipeline__lead strong {
  color: var(--scia-text-title);
  font-weight: 600;
}

.pipeline__done-note {
  margin-left: 8px;
  color: var(--scia-text-muted);
}

/* 8 段等分。段与段之间用 2px 空隙 + 圆角，读成"流水线上的一节"而不是 8 个按钮 */
.pipeline__track {
  display: grid;
  grid-template-columns: repeat(8, 1fr);
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
  height: var(--pipeline-h);
}

.pipeline__item {
  min-width: 0;
  display: flex;
}

.pipeline__seg {
  flex: 1 1 auto;
  min-width: 0;
  height: 100%;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 8px;
  border: 1px solid var(--scia-border);
  background: var(--scia-surface);
  color: var(--scia-text-body);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
  /* 只过渡颜色：几何变化在滚动中会抖 */
  transition:
    background-color 0.15s var(--scia-ease),
    border-color 0.15s var(--scia-ease),
    color 0.15s var(--scia-ease);
}

/* 首尾圆角，中间保持方角 —— 连起来才像一条流水线 */
.pipeline__item:first-child .pipeline__seg {
  border-radius: var(--scia-radius-tag) 0 0 var(--scia-radius-tag);
}
.pipeline__item:last-child .pipeline__seg {
  border-radius: 0 var(--scia-radius-tag) var(--scia-radius-tag) 0;
}

.pipeline__seg:hover {
  background: var(--scia-hover-fill);
}

/* 只读态：没有 hover 反馈（hover 在用户心里等于"可点"，点了没反应更糟） */
.pipeline__seg--static,
.pipeline__seg--static:hover {
  background: var(--scia-surface);
  cursor: default;
}

.pipeline__seg--static.pipeline__seg--done,
.pipeline__seg--static.pipeline__seg--done:hover {
  background: var(--scia-surface-sunken);
}

.pipeline__seg--static.pipeline__seg--current {
  background: var(--scia-primary-soft);
}

/* 已完成：淡底 + 实心点。**不用绿色**：绿色在本产品只表示"通过/成功"状态，
   流程走过不是成就，只是位置。 */
.pipeline__seg--done {
  background: var(--scia-surface-sunken);
  border-color: var(--scia-border);
  color: var(--scia-text-muted);
}

.pipeline__seg--current {
  background: var(--scia-primary-soft);
  border-color: var(--scia-primary);
  color: var(--scia-primary);
  font-weight: 600;
}

/* 待办徽标：琥珀底。**这是琥珀的合法用法**（需人工处理），
   与 ㉓ 定下的"琥珀只做需核实/待办语义"一致。 */
.pipeline__seg--badged {
  border-color: var(--scia-tone-amber-border);
}

.pipeline__dot {
  flex: 0 0 auto;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  border: 1px solid var(--scia-text-muted);
  background: transparent;
}

.pipeline__seg--done .pipeline__dot {
  border-color: var(--scia-text-muted);
  background: var(--scia-text-muted);
}

.pipeline__seg--current .pipeline__dot {
  border-color: var(--scia-primary);
  background: var(--scia-primary);
}

.pipeline__label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pipeline__badge {
  flex: 0 0 auto;
  min-width: 16px;
  height: 16px;
  margin-left: auto;
  padding: 0 4px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 999px;
  background: var(--scia-tone-amber-bg);
  color: var(--scia-tone-amber-dark);
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
}

/* 矮视口（1280×800 这类）：把段高从 40 压到 32。
 *
 * 判据用**高度**不用宽度：首页是 B 档（不许页面滚动），瓶颈永远是垂直方向。
 * 实测 1280×800 下 40px 会让学生端卡片体溢出 3px、导师端表格溢出 6px；
 * 压到 32px 省 8px，两处都不再溢出。1440×900 有富余，保持 40px 不必要地矮。
 *
 * 32px 里放 12px 字仍然垂直居中留 10px 上下，不影响可读性。 */
@media (max-height: 850px) {
  .pipeline {
    --pipeline-h: 32px;
  }
}

/* 窄屏：8 列会挤成"文…"，改成两行 4 列 —— 仍是一条时间轴，不折叠成下拉 */
@media (max-width: 1100px) {
  .pipeline__track {
    grid-template-columns: repeat(4, 1fr);
    height: auto;
    gap: 4px;
  }
  .pipeline__seg {
    height: var(--pipeline-h);
    border-radius: var(--scia-radius-tag);
  }
}

.pipeline--compact .pipeline__lead {
  display: none;
}
</style>
