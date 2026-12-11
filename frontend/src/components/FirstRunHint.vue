<script setup lang="ts">
/**
 * 首次进入的一句话引导。
 *
 * ## 为什么需要
 *
 * 侧栏 17 个菜单，第一次打开的人不知道从哪开始。工作台顶部虽有八段流程时间轴，
 * 但那是「我现在在第几步」，不是「我该先点哪个」—— 对第一次来的人，两者不是一回事。
 *
 * ## 三条设计约束
 *
 * 1. **只占一行**。工作台的纵向预算很紧（页头 + 3 个 KPI + 下半区两栏要塞进 751px），
 *    加一块引导卡片会直接把下半区顶出视口。
 * 2. **可关且记住**。用过一次就不需要了；关掉后写 localStorage，
 *    不给已经熟悉的人反复看到同一句话。
 * 3. **给的是动作不是说明**。写「从文献库开始」，不写「本系统包含文献管理能力」。
 *
 * ## 为什么不做多步引导（spotlight / 遮罩）
 *
 * 多步引导要拦截点击、定位元素、维护步骤状态，而它的收益是「第一次」这一次。
 * 一句话 + 一个按钮能拿到八成效果，剩下两成交给「体验指南.md」。
 *
 * ## 2026-12-11（L1-3b）：从「只说一条路」改成「三条路，按需展开」
 *
 * 原来只有一句「建议从文献库开始」。问题在于**研究生的起点不止一个**：
 * 有的人有题目要去找文献，有的人手上已经有一堆 PDF 要理清，有的人是被催着要写。
 * 只指一条路，后两种人会觉得"这提示跟我无关"，然后关掉它 ——
 * 而关掉之后再也没有任何引导。
 *
 * 改法：默认仍是**一行**（`firstRunHint` 的布局预算没变），
 * 一句话 + 一个「看看哪三条」小链接；点开才在原地展开三列。
 *
 * ### 为什么展开的不是卡片墙而是三列小块
 *
 * 用 `GuideCard` —— 那个组件原本是三选一弹层的排版语言（已按需求删掉机制，留下样式）。
 * 三列在展开态才出现，且展开是**用户主动**的：他知道自己要花 100px 看这个，
 * 而不是被强塞。收起时回到一行，高度归还。
 *
 * ### 为什么展开态允许把页面顶出一点
 *
 * 实测工作台 main 751px、已用 705px，余量 46px。三列卡约 150px，展开必然溢出 100px 左右。
 * 这是**可接受**的：它由用户点击触发、随时可收起，且溢出发生在用户明确要看内容的时候。
 * 而如果做成常驻，就会像原来注释警告的那样「把下半区顶出视口」——
 * 那是用户没要求却付出代价。
 */
import { computed, ref } from "vue";
import { useRouter } from "vue-router";

import GuideCard, { type GuideColumn } from "@/components/GuideCard.vue";

const STORAGE_KEY = "scia_onboard_dismissed_v1";

const router = useRouter();

/** 关闭状态。读 localStorage 失败（隐私模式）时默认显示 —— 宁可多显示一次 */
const dismissed = ref<boolean>(readDismissed());

const visible = computed<boolean>(() => !dismissed.value);

function readDismissed(): boolean {
  try {
    return window.localStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

function dismiss(): void {
  dismissed.value = true;
  try {
    window.localStorage.setItem(STORAGE_KEY, "1");
  } catch {
    // 写不进去也不影响本次关闭（只是下次还会出现）
  }
}

/**
 * 展开/收起三列。
 *
 * 状态不持久化 —— 展开是"我现在想看看"，刷新后回到一行更合适。
 * 刻意不存 localStorage：存了的话，某次点开之后**每次进首页都是展开态**，
 * 页面被顶出 100px 而用户不记得自己点过 —— 这种"上次的选择变成永久状态"
 * 正是 `scia_extra_menu_open` 那套按角色分键要绕开的坑。
 */
const expanded = ref<boolean>(false);

/** 三条最常走的路。文案写用户的原话，不写功能名。 */
const PATHS: GuideColumn[] = [
  {
    label: "我有题目，想找文献",
    detail: "检索、入库、按方向归类",
    to: "/search",
    note: "3 步到第一批结果",
  },
  {
    label: "我有一堆文献，想理清",
    detail: "导入、查重、读、记笔记",
    to: "/library",
  },
  {
    label: "我要开始写",
    detail: "综述、论文、投稿",
    to: "/reviews",
  },
];

function goPath(to: string): void {
  dismiss();
  void router.push(to);
}

function goLibrary(): void {
  dismiss();
  void router.push("/library");
}
</script>

<template>
  <div v-if="visible" class="onboard">
    <!-- 收起态：一行。**这是默认形态**，高度 40px 左右，不参与 workspace 的高度争夺。 -->
    <div class="onboard__row">
      <p class="onboard__text">
        <span class="onboard__lead">第一次用？</span>
        建议从<b>文献库</b>开始 —— 那是这条链路的第一段，后面每一步都用得上它的产出。
        <button type="button" class="onboard__more" @click="expanded = true">
          还有两种起点
        </button>
      </p>
      <button type="button" class="onboard__go" @click="goLibrary">去文献库</button>
      <button type="button" class="onboard__close" aria-label="不再显示这条提示" @click="dismiss">
        知道了
      </button>
    </div>

    <!-- 展开态：**浮层**，绝对定位，不占文档流。
         为什么不原地撑开：实测 1440×900 下工作台两张卡片从 270px 压到 88px，
         内容被截断 —— `mainOverflow` 仍是 0（grid 会压缩而不是撑破），
         所以"没溢出"这个判据在这里失效，得看卡片实际高度。
         浮层方案不动布局，等于零代价。 -->
    <div v-if="expanded" class="onboard__pop">
      <div class="onboard__pop-card">
        <div class="onboard__pop-head">
          <span class="onboard__lead">从哪开始都行</span>
          <button type="button" class="onboard__close" @click="expanded = false">收起</button>
        </div>
        <GuideCard
          eyebrow="三条最常走的路"
          title="点一条直接进到那个位置"
          description="不用先想清楚整套流程，进去之后每一步都能回头。"
          :columns="PATHS"
          @go="goPath"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 一行式：左侧说明 + 右侧两个动作。
   不用卡片（边框/底色/阴影）—— 它是页面上最不需要被"框住"的东西。 */
.onboard {
  /* `position: relative` 是浮层的定位基准 —— 锚在这条提示本身，
     而不是页面顶部：用户点的是这里，展开的内容就该从这里长出来。 */
  position: relative;
  flex: 0 0 auto;
  padding: 7px 0 7px 12px;
  border-left: 2px solid var(--ink-900);
}

/* 展开浮层：绝对定位、贴在这条提示下方、不占文档流。
   z-index 走变量（`--z-popover` = 跟随锚点的轻量浮层，正是本场景）。
   宽度 600px 上限：三列各 190px 左右，能放下「我有一堆文献，想理清」这种 11 字标题。 */
.onboard__pop {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: var(--z-popover);
  width: min(600px, 92vw);
}

.onboard__pop-card {
  padding: 14px 16px;
  border: 1px solid var(--rule-strong);
  border-radius: 4px;
  background: var(--paper-0);
  /* 极轻一层投影：它浮在内容上，不给个边就与底下的卡片糊在一起。
     用主题变量之外的半透明墨，与 hover-wash 同一族。 */
  box-shadow: 0 8px 24px rgba(22, 24, 29, 0.10);
}

.onboard__pop-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

/* 收起态：一行，与改造前完全一致的布局与高度 */
.onboard__row {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

/* 「还有两种起点」：行内小链接，权重低于「去文献库」——
   后者是推荐路径，前者是"我不走这条"。两者不该同样显眼。 */
.onboard__more {
  margin-left: 6px;
  padding: 0;
  border: 0;
  background: none;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  text-decoration: underline;
  cursor: pointer;
}

.onboard__more:hover {
  color: var(--ink-900);
}

.onboard__text {
  flex: 1 1 auto;
  min-width: 0;
  margin: 0;
  font-size: var(--fs-micro);
  line-height: 1.6;
  color: var(--ink-600);
}

.onboard__text b {
  font-weight: var(--fw-bold);
  color: var(--ink-900);
}

/* 「第一次用？」比正文略重：它是这一行的语气起点，不靠颜色靠字重 */
.onboard__lead {
  margin-right: 6px;
  font-weight: var(--fw-bold);
  color: var(--ink-900);
}

.onboard__go {
  flex: 0 0 auto;
  padding: 2px 0;
  border: 0;
  background: none;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-900);
  font-weight: var(--fw-bold);
  cursor: pointer;
  box-shadow: inset 0 -1px 0 var(--ink-900);
}

.onboard__go:hover {
  color: var(--ink-hover);
}

.onboard__close {
  flex: 0 0 auto;
  padding: 2px 0;
  border: 0;
  background: none;
  font-family: inherit;
  font-size: var(--fs-micro);
  color: var(--ink-400);
  cursor: pointer;
}

.onboard__close:hover {
  color: var(--ink-900);
}
</style>
