<script setup lang="ts">
/**
 * PageShell —— 26 个页面共用的「页头 + 三态」外壳。
 *
 * ## 它解决什么
 *
 * 迁移前 26 个页面各写各的页头：11 个有 `page-head`、2 个用 `axis-head`、
 * 其余十几个靠 `FallbackPageHead` 从路由 meta 里猜标题。后果是同一个概念
 * 有三种说法，新加页面必然漏。这一层统一之后，页头只有一处实现。
 *
 * ## 三种骨架（`skeleton`）
 *
 * | 值 | 页头形态 | 适用页 |
 * |---|---|---|
 * | `plain` | `<header class="page-head">`：左标题 + 右按钮 | 列表/台账型（成果、实验、选题…）|
 * | `axis` | `<header class="axis-head">`：只有标题 + 副标题，按钮竖排在标题下 | 走轴—面的页（文献库、论文）|
 * | `canvas` | `<div class="tool-bar">`：标题与按钮压进同一条横线 | 画布类（绘图、示意、问答）|
 *
 * **`axis` 档按钮为什么竖排**：轴只有 236px，横排三个按钮会折行，折行就顶高轴、
 * 把筛选组挤出首屏。`canvas` 档反过来 —— 画布页不能有轴，标题必须让位给画布。
 *
 * ## 三态
 *
 * `loading` 优先于 `error`（正在重试时不该还显示上一次的红条）。
 * **页头在三态里始终渲染** —— 骨架屏和错误页也要让用户知道自己在哪一页。
 * 只有内容区（默认插槽）被替换。
 *
 * ## primary 唯一
 *
 * `primary` 一个，`actions` 是其余操作。**actions ≥ 2 时全部收进「更多」**：
 * 一页只有一个主任务（design-v2 §4.3），次操作同时铺在页头上会跟 primary 抢焦点。
 * 只有 1 个 action 时直接显示 —— 为一次点击专门开下拉不划算。
 */
import { computed, inject, onBeforeUnmount } from "vue";

export interface PageAction {
  /** 稳定标识，用作 v-for key 与下拉的 command */
  key: string;
  label: string;
  disabled?: boolean;
  onClick: () => void;
}

const props = withDefaults(
  defineProps<{
    /** 页面唯一 H1 */
    title: string;
    /** 一句话「现在做什么」。**不写「本页面支持…」**，写用户接下来该干什么 */
    hint?: string;
    /** 眉标（如「产出」「工具」），`axis` 档不用 */
    eyebrow?: string;
    /**
     * 是否显示 `#stats` 插槽的位置（L3-2，2026-12-11）。
     *
     * ## 为什么是「一个插槽 + 一个开关」而不是 `stats: string`
     *
     * 读数不是一句话，是**几个数字 + 各自可点**（「202 篇文献 · 11 篇有全文 ·
     * 198 篇已建索引」其中三个都能跳到对应筛选）。传字符串就点不了，
     * 传结构化数组则要把「点谁」这件事塞进 PageShell —— 那是页面自己的知识。
     *
     * ## 为什么需要显式开关
     *
     * 不传时 `$slots.stats` 仍有值（父组件写了 `<template #stats>` 就算），
     * 而有些页面加载完成前不该占位（骨架期）。用布尔开关让页面自己决定何时显示。
     */
    statsVisible?: boolean;
    /** 唯一主操作 */
    primary?: PageAction;
    /** 其余操作，≥2 个时收进「更多」 */
    actions?: PageAction[];
    skeleton?: "plain" | "axis" | "canvas";
    /** 内容区正在加载 → 显示骨架屏 */
    loading?: boolean;
    /** 非空即错误态。空串 / undefined 视为正常 */
    error?: string;
    /** 错误态点「重试」时调用 */
    onRetry?: () => void;
    /** 错误态补充说明。留空用通用那句；有「哪些功能仍可用」时要显式给 */
    errorHint?: string;
    /** 骨架屏渲染几行（列表页给 6，表单页给 3） */
    skeletonRows?: number;
    /**
     * 嵌入模式：**不渲染页头**（L2，2026-12-11）。
     *
     * ## 什么时候用
     *
     * 页面被嵌进「工作台外壳」时。外壳已经有一条自己的页头
     * （工作台名 + 四个视图页签），页面再渲染一次页头就是**双层标题** ——
     * 屏幕上会出现「材料」和「文献库」两个 h1 上下挨着，读起来像两个页面拼一起。
     *
     * ## 为什么不干脆让外壳去改页面
     *
     * 10 个页面、1.4 万行。为了去掉一个页头去改 10 个文件，是不必要的风险 ——
     * 而这 10 个页面**仍然要能独立访问**（旧路由重定向后直达、外部书签），
     * 那时页头是必须的。
     *
     * 所以做成开关：外壳里传 `embedded`，独立访问时不传。同一个组件、两种用法。
     *
     * ## 嵌入时 `loading` / `error` 仍然生效
     *
     * 它们渲染的是**内容区**的骨架与错误条，不是页头的一部分。
     * 嵌入时页面照样需要它们。
     */
    embedded?: boolean;
    /**
     * 页头不带下边距。**页面根是 flex + gap 布局时必须传 true**。
     *
     * 原因：迁移前页面靠 `.achievement-page > .page-head { margin-bottom: 0 }`
     * 这类 scoped 子选择器把页头间距让给容器的 `gap`。迁到 PageShell 后
     * header 上带的是 PageShell 自己的 scopeId，父组件的 scoped 选择器
     * **不再命中**（静默失效），页头下边距会从 0 变回全局的 16px，
     * 整页被往下推一截（achievements 实测末元素底 1626 → 1642）。
     *
     * 所以把这个契约显式化：flex 页面传 flush，间距全交给 gap。
     */
    flush?: boolean;
  }>(),
  {
    hint: "",
    statsVisible: false,
    eyebrow: "",
    actions: () => [],
    skeleton: "plain",
    loading: false,
    error: "",
    errorHint: "",
    skeletonRows: 5,
    flush: false,
    embedded: false,
  },
);

/**
 * 是否处在工作台外壳里（L2，2026-12-11）。
 *
 * ## 为什么用 provide/inject 而不是让 10 个页面各传一个 prop
 *
 * 材料工作台嵌了 4 个页面，将来构思/验证/写作还要嵌 6 个 ——
 * 一共 10 个页面要加 `:embedded="true"`。加 prop 的话：
 * ① 改 10 个文件的模板；② 以后新增一个被嵌页面时容易忘；③ 页面自己
 *   其实**不关心**这件事（它只是恰好被放进了外壳）。
 *
 * provide/inject 让"我在外壳里"成为**环境**而不是**参数**：
 * 页面代码一个字不用改，PageShell 自己发现所处的环境就关掉页头。
 *
 * ## `embedded` prop 仍然保留
 *
 * 给少数"我知道我在外壳里，但想显式声明"的场合（也便于测试单独传参）。
 * 两者取或：prop 为真 或 inject 到真，都算嵌入。
 */
const injectedEmbedded = inject<boolean>("workbenchEmbedded", false);

const isEmbedded = computed<boolean>(() => props.embedded || injectedEmbedded);

/** actions ≥ 2 才收下拉；1 个直接露出 */
const folded = computed(() => props.actions.length >= 2);
const inlineActions = computed(() =>
  props.actions.length === 1 ? props.actions : [],
);

function run(action: PageAction): void {
  if (action.disabled) {
    return;
  }
  action.onClick();
}

function onCommand(key: string): void {
  const found = props.actions.find((a) => a.key === key);
  if (found) {
    run(found);
  }
}

/**
 * `axis` 档把主操作放标题下面时，按钮如果声明了 `disabled` 也要能正确禁用。
 * 这里不做额外处理 —— el-button 自己认 disabled，传下去即可。
 */

onBeforeUnmount(() => {
  // 占位：本组件目前不持有定时器/监听器。留这个钩子是为了将来加轮询时
  // 不会忘记清理（切页不停轮询会叠请求，见 B2-8 的踩坑记录）。
});
</script>

<template>
  <!-- ================= canvas：标题与工具压进一条 ================= -->
  <div
    v-if="skeleton === 'canvas' && !isEmbedded"
    class="tool-bar page-shell__canvas"
    :class="{ 'page-shell--flush': flush }"
  >
    <h1 class="page-shell__canvas-title">{{ title }}</h1>
    <span v-if="hint" class="page-shell__canvas-hint">{{ hint }}</span>
    <div v-if="statsVisible && $slots.stats" class="page-shell__stats">
      <slot name="stats" />
    </div>
    <div class="page-shell__canvas-actions">
      <slot name="actions-extra" />
      <el-button
        v-for="a in inlineActions"
        :key="a.key"
        size="small"
        :disabled="a.disabled"
        @click="run(a)"
      >
        {{ a.label }}
      </el-button>
      <el-dropdown v-if="folded" trigger="click" @command="onCommand">
        <el-button size="small">更多</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item
              v-for="a in actions"
              :key="a.key"
              :command="a.key"
              :disabled="a.disabled"
            >
              {{ a.label }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <el-button
        v-if="primary"
        size="small"
        type="primary"
        :disabled="primary.disabled"
        @click="run(primary)"
      >
        {{ primary.label }}
      </el-button>
    </div>
  </div>

  <!-- ================= axis：标题 + 副标题，按钮竖排在下面 ================= -->
  <header
    v-else-if="skeleton === 'axis' && !isEmbedded"
    class="axis-head page-shell__axis"
    :class="{ 'page-shell--flush': flush }"
  >
    <h1 class="axis-title">{{ title }}</h1>
    <p v-if="hint" class="axis-sub">{{ hint }}</p>
    <div v-if="statsVisible && $slots.stats" class="page-shell__stats">
      <slot name="stats" />
    </div>
    <slot name="head-extra" />
    <div v-if="primary || actions.length || $slots['actions-extra']" class="page-shell__axis-actions">
      <slot name="actions-extra" />
      <el-button
        v-if="primary"
        size="small"
        type="primary"
        :disabled="primary.disabled"
        @click="run(primary)"
      >
        {{ primary.label }}
      </el-button>
      <el-button
        v-for="a in inlineActions"
        :key="a.key"
        size="small"
        :disabled="a.disabled"
        @click="run(a)"
      >
        {{ a.label }}
      </el-button>
      <el-dropdown v-if="folded" trigger="click" @command="onCommand">
        <el-button size="small">更多</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item
              v-for="a in actions"
              :key="a.key"
              :command="a.key"
              :disabled="a.disabled"
            >
              {{ a.label }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>
  </header>

  <!-- ================= plain：左标题 + 右按钮，横贯整行 ================= -->
  <header v-else-if="!isEmbedded" class="page-head page-shell__plain" :class="{ 'page-shell--flush': flush }">
    <div class="page-head__text">
      <p v-if="eyebrow" class="page-eyebrow">{{ eyebrow }}</p>
      <h1>{{ title }}</h1>
      <p v-if="hint" class="page-sub">{{ hint }}</p>
      <div v-if="statsVisible && $slots.stats" class="page-shell__stats">
        <slot name="stats" />
      </div>
      <!-- 页头内附加内容（如首页的八段流程时间轴）。
           它不是「操作」，也不是「副标题」—— 是「你在第几步」的页面自身语境，
           所以进 .page-head__text 而不是进 actions 区。 -->
      <slot name="head-extra" />
    </div>
    <div v-if="primary || actions.length || $slots['actions-extra']" class="page-head__actions">
      <slot name="actions-extra" />
      <el-button
        v-for="a in inlineActions"
        :key="a.key"
        size="small"
        :disabled="a.disabled"
        @click="run(a)"
      >
        {{ a.label }}
      </el-button>
      <el-dropdown v-if="folded" trigger="click" @command="onCommand">
        <el-button size="small">更多</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item
              v-for="a in actions"
              :key="a.key"
              :command="a.key"
              :disabled="a.disabled"
            >
              {{ a.label }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <el-button
        v-if="primary"
        size="small"
        type="primary"
        :disabled="primary.disabled"
        @click="run(primary)"
      >
        {{ primary.label }}
      </el-button>
    </div>
  </header>

  <!-- ================= 内容区：三态 ================= -->
  <!-- 顺序有意义：**loading 必须排在 error 前面**。
       点「重试」后父组件会置 loading=true，但 error 往往还没清空（请求还没回来）。
       若 error 优先，重试期间会一直挂着旧红条 + 可重复点的「重试」按钮。
       这条是单测逼出来的：断言「两者同时给时出骨架」一开始是红的。 -->

  <!-- 嵌入模式的操作行（L2，2026-12-11）。
       ## 为什么不能只"跳过页头"
       页头上不只是标题 —— 还有 `#actions-extra`（WorkTrace 这类身份信息）、
       次操作、`primary` 主操作。直接跳过页头会把「生成方案」这个主按钮一起丢掉，
       用户进去发现这页没有操作入口。

       所以嵌入时把**操作**原样搬到内容区顶部，只去掉大标题与副标题。
       这也符合分工：工作台外壳负责"我在哪个工作台"，页面负责"这一块做什么"。

       ## 为什么用独立根节点而不是包一层
       本组件是多根 fragment（见内容区注释）。包 wrapper 会让
       `.idea-page > .page-card` 这类子选择器全部失效。这里是**并列**一根，不包。 -->
  <!-- 嵌入模式的一行读数（L3-2 收尾，2026-12-12）。
       ## 为什么必须单独留这一根
       三个页头分支的条件里都带 `!isEmbedded` —— 嵌入工作台时整条页头被跳过，
       而 `#stats` 就挂在页头里面，于是**读数跟着一起消失**。
       结果是：L3-2 唯一做完的综述页，在真实入口 `/write` 里看不到那行数字 ——
       同一份代码走 `/reviews` 有、走 `/write` 没有，而用户日常走的是后者。

       这正是本项目的老毛病：能力存在、测试通过、入口处看不见。

       ## 位置
       紧跟工作台页签、在操作行之前 —— 与普通页头里「标题 → 读数 → 操作」同序。

       ## 为什么不包一层
       本组件是多根 fragment（见内容区注释）。包 wrapper 会让
       `.idea-page > .page-card` 这类子选择器失效。这里是**并列**一根。 -->
  <div
    v-if="isEmbedded && statsVisible && $slots.stats"
    class="page-shell__stats page-shell__embedded-stats"
  >
    <slot name="stats" />
  </div>

  <div
    v-if="isEmbedded && (primary || actions.length || $slots['actions-extra'])"
    class="page-shell__embedded-bar"
  >
    <slot name="actions-extra" />
    <el-button
      v-for="a in inlineActions"
      :key="a.key"
      size="small"
      :disabled="a.disabled"
      @click="run(a)"
    >
      {{ a.label }}
    </el-button>
    <el-dropdown v-if="folded" trigger="click" @command="onCommand">
      <el-button size="small">更多</el-button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item
            v-for="a in actions"
            :key="a.key"
            :command="a.key"
            :disabled="a.disabled"
          >
            {{ a.label }}
          </el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
    <el-button
      v-if="primary"
      size="small"
      type="primary"
      :disabled="primary.disabled"
      @click="run(primary)"
    >
      {{ primary.label }}
    </el-button>
  </div>

  <!-- 骨架屏：形状跟着 skeleton 走，行高刻意贴近真实行高（B2-16 会逐页校准） -->
  <div v-if="loading" class="page-shell__skeleton" aria-busy="true" aria-live="polite">
    <span class="sr-only">正在加载</span>
    <div v-if="skeleton === 'axis'" class="page-shell__sk-axis">
      <div v-for="i in 4" :key="i" class="page-shell__sk-line" :style="{ width: `${88 - i * 12}%` }" />
    </div>
    <template v-else>
      <div class="page-shell__sk-toolbar" />
      <div
        v-for="i in skeletonRows"
        :key="i"
        class="page-shell__sk-line page-shell__sk-line--row"
      />
    </template>
  </div>

  <!-- 错误态：常驻红条 + 重试。不用 toast —— toast 会自己消失，用户回头就看不到原因 -->
  <div v-else-if="error" class="page-shell__error">
    <el-alert type="error" show-icon :closable="false" :title="error">
      <template #default>
        <div class="page-shell__error-body">
          <span>{{ errorHint || "内容没能加载出来。可以重试一次；一直失败请确认后端服务是否在运行。" }}</span>
          <el-button v-if="onRetry" size="small" @click="onRetry">重试</el-button>
        </div>
      </template>
    </el-alert>
  </div>

  <!-- 内容区**不包 wrapper**：本组件故意是多根 fragment。
       包一层 div 会让 `.idea-page > .page-card`、`.workspace > .workspace__card`
       这类子选择器全部失效（迁移后卡片成了孙辈），表现为「KPI 卡突然能压缩、
       间距规则失效」—— 26 页各有一批子选择器，改起来比不包更贵。
       计数器问题改由 `.layout__main` 统一 reset 解决，见 layout.css。 -->
  <slot v-else />
</template>

<style scoped>
/* 全部走 token，不写字面值 —— `verify:color` / `verify:fontsize` 是零容忍的 */

.page-shell__canvas {
  /* 标题压进工具条：17px 是「区块标题」档，不是 30px 页面主标题 ——
     画布页的视觉重心是画布，标题写 30px 会跟画布抢注意力。 */
  gap: 12px;
}

.page-shell__canvas-title {
  margin: 0;
  font-family: var(--ff-serif);
  font-size: var(--fs-title);
  font-weight: var(--fw-normal);
  line-height: 1.3;
  letter-spacing: 0;
  color: var(--ink-900);
  flex: 0 0 auto;
}

.page-shell__canvas-hint {
  font-size: var(--fs-label);
  color: var(--ink-400);
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.page-shell__canvas-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
  flex: 0 0 auto;
}

/* flush：页头下边距归零，间距交给页面容器的 gap。
   特异性要到 (0,2,0) 才压得住 `.layout .page-head`(0,2,0) 的 `margin: 0 0 16px`
   —— 这里用 `.page-head.page-shell--flush` 两个类，同为 (0,2,0)，
   但本文件的样式在 layout.css **之后**加载（组件样式随组件 chunk 注入），
   同特异性后者胜。为稳妥再加一条 `.layout` 前缀的兜底规则见 layout.css。 */
.page-head.page-shell--flush,
.axis-head.page-shell--flush,
.tool-bar.page-shell--flush {
  margin-bottom: 0;
}

.page-shell__axis-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 12px;
}

/* 嵌入模式的一行读数：紧贴页签下方，与内容左对齐。
   下边距 8px 把它与「操作行 / 页面内容」分开 —— 读数属于"这一页有多少"，
   不是内容的一部分；贴太近会被读成第一行正文。 */
.page-shell__embedded-stats {
  margin-bottom: 8px;
}

/* 嵌入模式的操作行：右对齐、只占一行高度。
   不给下边距 —— 它下面紧跟页面自己的内容，间距由页面决定（页面最清楚自己要多少）。 */
.page-shell__embedded-bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}

/* 只有一个"空痕迹条"的操作行不该占位（2026-12-12）。
 *
 * 判据是 `$slots['actions-extra']` 有没有**写**，不是内容**渲不渲染** ——
 * 页面写了 `<template #actions-extra><div class="page-head__trace"><WorkTrace /></div></template>`
 * 就算有，而 `WorkTrace` 在没有操作记录时自己 `v-if` 掉。留下的
 * `<div class="page-head__trace"><!----></div>` 是 height:0 的空壳，
 * 但它在 flex 容器里仍吃两段 gap + 自己的 4px 下边距 —— `/ideate` 实测 **40px**。
 *
 * 为什么不用 `:empty`：这个 div 里有一个子元素（那个空壳），`:empty` 不匹配。
 *
 * 为什么写成这个**窄条件**：只隐藏「唯一子节点是空痕迹条」的操作行。
 * 页面上还有别的东西（按钮、radio 组）时第一条不成立，规则立即失效 ——
 * `/graph` `/reader` `/mentor` 往这里放的是 `el-radio-group`（渲染成 label 不是 button），
 * 用「有没有按钮」当判据会把它们一起隐藏掉。 */
.page-shell__embedded-bar:has(> .page-head__trace:empty):not(:has(> *:not(.page-head__trace))) {
  display: none;
}

/* 嵌入时 WorkTrace 这类身份信息靠左，与右侧操作分开 */
.page-shell__embedded-bar :deep(.page-head__trace) {
  margin-right: auto;
}

.page-shell__error {
  margin-bottom: var(--scia-space-3);
}


.page-shell__error-body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

/* ---- 骨架屏 ----
   灰条用 --rule 而不是更深的色：骨架是「占位」不是「内容」，
   用深色会在加载完的瞬间产生一次亮度突变。
   圆角用 0 不用 4px —— 4px 在 verify:radius 里是**带语义的明文例外**
   （滚动条滑块 8px 宽、12×12 复选框），不是「好看的圆角」，不能新增。 */
.page-shell__skeleton {
  display: block;
}

.page-shell__sk-toolbar {
  height: 34px;
  border-radius: 0;
  background: var(--rule);
  opacity: 0.55;
  margin-bottom: 16px;
}

.page-shell__sk-axis {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.page-shell__sk-line {
  height: 12px;
  border-radius: 0;
  background: var(--rule);
  opacity: 0.55;
}

.page-shell__sk-line--row {
  height: 44px;
  margin-bottom: 8px;
  opacity: 0.4;
}
</style>
