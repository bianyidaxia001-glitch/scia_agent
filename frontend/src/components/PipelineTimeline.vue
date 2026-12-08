<script setup lang="ts">
/**
 * 九段科研流程时间轴（P5-㉖；2026-12-08 加「综述」段）。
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
 * 而实际它已经是 done。全完成由 `allDone` 单独表达（文案换成「九步已走完」），
 * 这里保持 -1 才能真正区分"停在最后一步"和"已经走完"。
 */
const currentIndex = computed<number>(
  () => props.stages.findIndex((s) => s.state === "current"),
);

const currentLabel = computed<string>(() => props.stages[currentIndex.value]?.label ?? "");

const allDone = computed<boolean>(
  () => props.stages.length > 0 && props.stages.every((s) => s.state === "done"),
);

/**
 * 「八步」/「九步」这类文案里的中文数字。
 *
 * ## 为什么不在模板里写死「八」
 *
 * 原来两处文案直接写「八步都走完了」「八步都有记录」。加综述段之后
 * 那句话会变成谎话（实际九步），而**没有任何测试会失败** ——
 * 文案错误不报错，只在用户读到的时候显得不严谨。
 *
 * 按 `stages.length` 现算，以后再加段也不用改这里。
 * 只处理个位数到二十：流水线不会有 21 段，写全表的收益为零。
 */
const CN_NUM = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十"];
const stepWord = computed<string>(() => {
  const count = props.stages.length;
  const text = count <= 10 ? CN_NUM[count] : String(count);
  return `${text}步`;
});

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
      <template v-if="allDone">{{ stepWord }}都走完了，从任一环节继续推进</template>
      <template v-else>
        <template v-if="currentIndex >= 0">
          第 <strong>{{ currentIndex + 1 }}</strong> / {{ stages.length }} 步：{{ currentLabel }}
        </template>
        <template v-else>
          {{ stepWord }}都有记录，按需继续补齐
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
/* v2（2026-12-02）：从「8 个并排按钮」改成「一条流水线」。
 *
 * 改造前：每段是一个带边框的小胶囊，段间 2px 空隙，首尾加圆角 ——
 * 视觉上读成 8 个独立的按钮，而不是一条有先后顺序的流程。
 *
 * 改造后：段间无缝，靠 1px 竖线分格，像稿纸上的刻度；当前段用
 * 印章红下划线标出（红色表达「现在在这里」，正是它的合法用法）。
 *
 * 判据：连续的横条 + 竖刻度 = 进度；分散的圆角块 = 一排开关。
 */

/* 高度集中在这里：首页首屏没有富余，调高度只改这一个值。 */
.pipeline {
  --pipeline-h: 38px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.pipeline__lead {
  /* 与下方时间轴留出呼吸：原来只有 0（紧跟 track 的上边线），
   * 看上去像「这句话是那条线的标签」。实测 tighter than 8px 就会读成一组。 */
  margin: 0 0 8px;
  font-size: var(--fs-micro, 11px);
  /* 1.2 → 1.5（2026-12-08）：11px 汉字在 1.2 下只剩 2px 余量，
   * 上下缘几乎贴住；中文正文档位下限是 1.5。这一条不是"稍微宽一点"的偏好，
   * 是小字号可读性的底线 —— 字号矩阵里 `11px / lh=13.2px / 比值 1.2`
   * 是唯一落在 1.25 以下的行，其余正文都在 1.5 以上。 */
  line-height: 1.5;
  color: var(--ink-400, #6b7178);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.pipeline__lead strong {
  color: var(--ink-900, #16181d);
  font-weight: var(--fw-bold, 600);
}

.pipeline__done-note {
  margin-left: 8px;
  color: var(--ink-400, #6b7178);
}

/* 8 段等分，段间无缝。段与段之间用竖线分格。
 *
 * ## 上边线为什么要去掉（2026-12-08 第三次修）
 *
 * 演变：
 *   - 最初上下都有边线 → 与页头墨线叠成「双线」，去掉下边线
 *   - 只剩上边线 → 但这条线**只到 624px**（它被 `.page-head__text` 收窄），
 *     而页头墨线是 1150px 通栏。同一屏里两条平行线一长一短，右端差 526px，
 *     读起来像「表格少了一列」—— 这是截图里最碍眼的一处
 *   - 现在：上边线也去掉，**只靠竖线分格**
 *
 * 去掉后靠什么分组？靠两层留白：
 *   ① `.pipeline__lead` 的下边距 8px（它上面一句话是这一组的说明）
 *   ② 步骤条上方与 `.page-head` 的 `gap`（10px）
 * 加上 8 条竖线 + 每段 143px 的等分，分组足够清楚 —— 而竖线本身
 * 就是「这是一条被切成 8 段的东西」的最直接表达，不需要再用横线框住。
 *
 * ## 为什么不用 `border-bottom` 代替
 *
 * 页头自己的 `.page-head { border-bottom }` 就在下方 47px 处，
 * 加下边线会重新变成双线。留白比第二条线干净。 */
.pipeline__track {
  display: grid;
  grid-template-columns: repeat(8, 1fr);
  gap: 0;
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
  padding: 0 10px;
  /* 分格靠左侧 1px 竖线，不再用 gap + 边框 */
  border: none;
  border-left: 1px solid var(--rule, #e2e2dc);
  background: transparent;
  color: var(--ink-600, #3d434b);
  font: inherit;
  font-size: var(--fs-label, 11.5px);
  cursor: pointer;
  /* 只过渡颜色：几何变化在滚动中会抖 */
  transition:
    background-color 0.15s ease,
    color 0.15s ease,
    box-shadow 0.15s ease;
}

/* 首段不需要左竖线 —— 那是整条流程的起始边 */
.pipeline__item:first-child .pipeline__seg {
  border-left: none;
}

.pipeline__seg:hover {
  background: var(--hover-wash);
  color: var(--ink-900, #16181d);
}

/* 只读态：没有 hover 反馈（hover 在用户心里等于"可点"，点了没反应更糟） */
.pipeline__seg--static,
.pipeline__seg--static:hover {
  background: transparent;
  color: var(--ink-600, #3d434b);
  cursor: default;
}

/* 已完成：文字退到弱灰，点填实心。**不用绿色** ——
   绿色在本产品只表示"通过/成功"，流程走过不是成就，只是位置。 */
.pipeline__seg--done {
  background: transparent;
  color: var(--ink-400, #6b7178);
}

.pipeline__seg--static.pipeline__seg--done {
  background: transparent;
}

/* 当前：透明底 + 印章红下划线 + 字重。不用浅蓝底块 ——
   那会让「当前」看起来像「选中了一个 tab」。 */
.pipeline__seg--current,
.pipeline__seg--static.pipeline__seg--current {
  background: transparent;
  color: var(--ink-900, #16181d);
  font-weight: var(--fw-bold, 600);
  box-shadow: inset 0 -2px 0 var(--seal, #b23a28);
}

/* 有积压：只把徽标数字标红，段本身不加底、不加边框。
   原来整段加琥珀边框，一段加框就等于给 8 段里挑出几个「高亮按钮」。 */
.pipeline__seg--badged {
  border-color: var(--rule, #e2e2dc);
}

.pipeline__dot {
  flex: 0 0 auto;
  width: 5px;
  height: 5px;
  border-radius: 50%;
  border: 1px solid var(--ink-400, #6b7178);
  background: transparent;
}

.pipeline__seg--done .pipeline__dot {
  border-color: var(--ink-400, #6b7178);
  background: var(--ink-400, #6b7178);
}

.pipeline__seg--current .pipeline__dot {
  border-color: var(--seal, #b23a28);
  background: var(--seal, #b23a28);
}

.pipeline__label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 积压数字：纯数字，不用胶囊底。
   胶囊是「标签」，而这里只需要读出一个数。 */
.pipeline__badge {
  flex: 0 0 auto;
  min-width: 12px;
  margin-left: auto;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  border-radius: 0;
  background: transparent;
  color: var(--seal, #b23a28);
  font-family: var(--ff-num, inherit);
  font-size: var(--fs-micro, 11px);
  font-weight: var(--fw-bold, 600);
  font-variant-numeric: tabular-nums;
  line-height: 1;
}

/* 矮视口（1280×800 这类）：把段高从 38 压到 32。
 *
 * 判据用**高度**不用宽度：首页是 B 档（不许页面滚动），瓶颈永远是垂直方向。
 * 实测 1280×800 下 40px 会让学生端卡片体溢出 3px、导师端表格溢出 6px；
 * 压到 32px 省 8px，两处都不再溢出。
 *
 * 32px 里放 11.5px 字仍然垂直居中留 10px 上下，不影响可读性。 */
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
    gap: 0;
    border-bottom: none;
  }
  .pipeline__seg {
    height: var(--pipeline-h);
    border-bottom: 1px solid var(--rule, #e2e2dc);
  }
  /* 两行布局时每行第 1 段不需要左竖线 */
  .pipeline__item:nth-child(4n + 1) .pipeline__seg {
    border-left: none;
  }
}

.pipeline--compact .pipeline__lead {
  display: none;
}
</style>
