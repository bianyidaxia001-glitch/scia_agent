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
 */
import { computed, ref } from "vue";
import { useRouter } from "vue-router";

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

function goLibrary(): void {
  dismiss();
  void router.push("/library");
}
</script>

<template>
  <div v-if="visible" class="onboard">
    <p class="onboard__text">
      <span class="onboard__lead">第一次用？</span>
      建议从<b>文献库</b>开始 —— 那是这条链路的第一段，后面每一步都用得上它的产出。
    </p>
    <button type="button" class="onboard__go" @click="goLibrary">去文献库</button>
    <button type="button" class="onboard__close" aria-label="不再显示这条提示" @click="dismiss">
      知道了
    </button>
  </div>
</template>

<style scoped>
/* 一行式：左侧说明 + 右侧两个动作。
   不用卡片（边框/底色/阴影）—— 它是页面上最不需要被"框住"的东西。 */
.onboard {
  display: flex;
  align-items: baseline;
  gap: 12px;
  flex: 0 0 auto;
  padding: 7px 0 7px 12px;
  border-left: 2px solid var(--ink-900);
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
