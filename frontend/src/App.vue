<script setup lang="ts">
/**
 * 全局错误边界（B2-19，2026-12-04）。
 *
 * ## 它解决什么
 *
 * 在此之前，任何一个组件在渲染期抛错（`undefined.xxx`、数组越界、
 * 第三方库内部异常），Vue 的处理是**把整个组件树卸载**——
 * 用户看到的是一片白屏，没有任何信息，只能刷新。
 * 而刷新后如果数据没变，会再白一次。
 *
 * 有了边界之后：错误被兜住，页面换成「出错了 + 返回工作台」，
 * 侧栏和其它页面照常可用。用户知道发生了什么，也知道怎么办。
 *
 * ## 为什么是 `onErrorCaptured` 而不是只在 `app.config.errorHandler`
 *
 * 两者**互补**，职责不同：
 *
 * | 位置 | 能做的事 | 局限 |
 * |---|---|---|
 * | `onErrorCaptured`（本组件）| 改自己的渲染状态 → 真的显示出错页 | 只能兜住**后代**组件 |
 * | `app.config.errorHandler`（main.ts）| 兜住一切（含根组件、异步回调）| **不能改渲染状态**，只能上报 |
 *
 * 只做后者的话，错误被「上报」了但界面还是白的；只做前者的话，
 * 根组件自己抛错没人兜。所以两处都做。
 *
 * ## 为什么 `return false`
 *
 * `onErrorCaptured` 的返回值决定错误是否继续向上传播：
 * - 返回 `false` = 已处理，不再冒泡到 `app.config.errorHandler`
 * - 返回 `undefined` = 继续冒泡（会被上报一次，但那一次也能让它显示）
 *
 * 这里两种都做了「显示 + 上报」，所以返回 `false` 避免重复上报。
 * **注意**：`errorHandler` 那条仍然会收到根组件与异步回调的错，那部分不受影响。
 *
 * ## 上报为什么必须带 route + 组件名
 *
 * 光记 `console.error(error)` 的后果：用户说「它白屏了」，你打开日志看到
 * `TypeError: Cannot read properties of undefined (reading 'map')` ——
 * 26 个页面里哪一页、哪个组件？没有这两条信息等于没上报。
 */
import { computed, onErrorCaptured, ref } from "vue";
import { useRoute, useRouter } from "vue-router";

import zhCn from "element-plus/es/locale/lang/zh-cn";

const route = useRoute();
const router = useRouter();

/** 捕获到的错误。非空即显示出错页。 */
const captured = ref<{ message: string; component: string } | null>(null);

/**
 * 从 Vue 的组件实例上取名字。
 *
 * 优先 `name`（`defineOptions({ name })` 或 SFC 文件名推导），
 * 退到 `__name`（Vue 3 SFC 编译产物），最后给「未知组件」。
 */
function componentNameOf(instance: unknown): string {
  if (typeof instance !== "object" || instance === null) {
    return "未知组件";
  }
  /**
   * 依次试四个位置。
   *
   * `onErrorCaptured` 给的是 **ComponentInternalInstance**，它的形状随场景变：
   * - 普通组件：`instance.type.name`（`defineOptions({name})` 或 SFC 文件名）
   * - `<script setup>` 编译产物：`instance.type.__name`
   * - 有些包装层（KeepAlive / Suspense / 路由组件）：真正的组件定义在 `$` · `inner` 里
   *
   * 第一版只查前两个，实测拿不到名字 → 显示「未知组件」→ 出错页最有用的
   * 定位信息就没了。这里把能想到的兜底都列出来，宁可多查两次。
   */
  const typed = instance as {
    type?: { name?: string; __name?: string };
    $?: { type?: { name?: string; __name?: string } };
    proxy?: { $options?: { name?: string } };
  };
  return (
    typed.type?.name ??
    typed.type?.__name ??
    typed.$?.type?.name ??
    typed.$?.type?.__name ??
    typed.proxy?.$options?.name ??
    "未知组件"
  );
}

onErrorCaptured((error, instance) => {
  const component = componentNameOf(instance);
  const message = error instanceof Error ? error.message : String(error);

  // 上报：带 route + 组件名，否则日志里只有一句 TypeError，定位不到页面
  console.error(
    `[组件错误] route=${route.fullPath} component=${component}`,
    error,
  );

  captured.value = { message, component };
  // 已处理，不再冒泡（避免 app.config.errorHandler 重复上报同一个错）
  return false;
});

/**
 * 「返回工作台」。
 *
 * **必须先跳转、再清状态**。反过来的话：清掉状态会立刻重新渲染
 * `<router-view/>`，而当前路由还是那个会抛错的页 → 又炸一次 → 状态又被设回来，
 * 用户看到错误页"闪了一下还在"。实测就是这个现象（单测抓到）。
 *
 * 跳转完成后路由已指向首页，此时清状态才会渲染出正常页面。
 */
async function goHome(): Promise<void> {
  await router.push("/");
  captured.value = null;
}

/** 「重试」：只清错误状态。组件会重新渲染一次 —— 若数据已恢复就能正常显示。 */
function retry(): void {
  captured.value = null;
}

/** 给用户看的错误摘要。**不显示堆栈**：用户看不懂，且可能带内部路径。 */
const summary = computed(() => captured.value?.message ?? "");
</script>

<template>
  <!-- 出错页。刻意不用 el-result：那个组件自己也可能因为 EP 内部状态异常而渲染失败，
       而这里是最后一道防线，只能用原生标签 + el-button（按钮最不可能坏）。 -->
  <div v-if="captured" class="boundary">
    <div class="boundary__panel">
      <p class="boundary__eyebrow">页面出错了</p>
      <h1 class="boundary__title">这一页没能正常显示</h1>
      <p class="boundary__desc">
        不是你的操作问题，是页面在渲染时遇到了意外。其它页面仍然可以正常使用。
      </p>

      <dl class="boundary__meta">
        <dt>出错的页面</dt>
        <dd>{{ route.path }}</dd>
        <dt>出错的组件</dt>
        <dd>{{ captured.component }}</dd>
        <dt>错误信息</dt>
        <dd class="boundary__message">{{ summary }}</dd>
      </dl>

      <div class="boundary__actions">
        <el-button type="primary" @click="goHome">返回工作台</el-button>
        <el-button @click="retry">重试</el-button>
      </div>

      <p class="boundary__hint">
        如果一直出错，把上面这三行信息告诉管理员，能直接定位到问题。
      </p>
    </div>
  </div>

  <!-- Element Plus 按需引入后，全局语言配置从 app.use(ElementPlus, { locale })
       移到 el-config-provider（分页器「共 X 条」、日期选择器等都要用语言包）。 -->
  <el-config-provider v-else :locale="zhCn">
    <router-view />
  </el-config-provider>
</template>

<style scoped>
/* 全部走 token。这一页要极简：它是异常状态，不该比正常页面更花哨。 */
.boundary {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  padding: var(--scia-space-6);
  background: var(--paper-1, #f7f7f4);
}

.boundary__panel {
  max-width: 560px;
  width: 100%;
  padding: var(--scia-space-6);
  background: var(--paper-0, #ffffff);
  border-top: 3px solid var(--ink-900, #16181d);
}

.boundary__eyebrow {
  margin: 0 0 var(--scia-space-2);
  font-size: 11px;
  letter-spacing: 0.16em;
  color: var(--ink-400, #6b7178);
}

.boundary__title {
  margin: 0 0 var(--scia-space-3);
  font-size: 17px;
  font-weight: 400;
  line-height: 1.4;
  color: var(--ink-900, #16181d);
}

.boundary__desc {
  margin: 0 0 var(--scia-space-4);
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--ink-600, #3d434b);
}

/* 三条定位信息：用 dl 而不是 ul —— 这是「名 → 值」的对应关系 */
.boundary__meta {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: var(--scia-space-1) var(--scia-space-3);
  margin: 0 0 var(--scia-space-4);
  padding: var(--scia-space-3) 0;
  border-top: 1px solid var(--rule, #e2e2dc);
  border-bottom: 1px solid var(--rule, #e2e2dc);
  font-size: 11.5px;
}

.boundary__meta dt {
  color: var(--ink-400, #6b7178);
  white-space: nowrap;
}

.boundary__meta dd {
  margin: 0;
  color: var(--ink-900, #16181d);
  word-break: break-all;
}

.boundary__actions {
  display: flex;
  gap: var(--scia-space-2);
}

.boundary__hint {
  margin: var(--scia-space-4) 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-400, #6b7178);
}
</style>
