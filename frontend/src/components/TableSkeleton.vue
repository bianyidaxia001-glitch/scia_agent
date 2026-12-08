<script setup lang="ts">
/**
 * 表格骨架屏（B2-16，2026-12-04；**用法在 2026-12-08 改了**）。
 *
 * ## 加载期请放进 `el-table` 的 `#empty` 插槽，不要放在表格外面
 *
 * 2026-12-08 实测（1440×900，演示库 20000 篇副本，接口 193ms）：
 *
 * | 放法 | 跳变 | 加载期用户看到 |
 * |---|---:|---|
 * | 不放骨架 | **0px** | 「文献库暂无数据」← **错误信息**（明明在拉数据） |
 * | 放表格外，height=698 | **89px** | 灰条 + 表格自己的「暂无数据」← 自相矛盾 |
 * | 放表格外，height=609（改对） | 0px | 灰条 + 「暂无数据」← 仍然矛盾 |
 * | **放 `#empty` 里** | **0px** | 灰条（正确） |
 *
 * 两个结论：
 *
 * 1. **`el-table` 的空态与有数据态高度相同**（body 高度本来就固定），
 *    所以「骨架消除跳变」在这个项目里是伪命题 —— 跳变本来就不存在，
 *    真正要解决的是**那句错误的「暂无数据」**。
 * 2. 写死 `height` 会随表格改动失效。历史上这个数字改过三次
 *    （206 → 424 → 698），每次都伴随一轮跳动，最后一次实测真实值已是 609。
 *    放进 `#empty` 后几何由表格自己决定，永远不会错。
 *
 * ## 什么时候还要用 `height`
 *
 * 表格外面没有 `#empty` 可用时（非 `el-table` 的自绘列表，如 `PaperDraftList`
 * 的草稿行）。那种情况仍走 `height`，**且必须实测**。
 *
 * ## 为什么单独一个组件，而不是各页写 div
 *
 * 计划表的验收判据最初是「切换时不跳」。跳不跳取决于骨架总高是否等于
 * 真实表格总高 —— 而 `el-table` 的行高**不是常数**：同一个表格里，
 * 有的行标签折成两行就比别人高 30px。
 *
 * 实测（1440×900，2026-12-04）：
 *
 * | 页 | 行数 | 总高 | 首行高 | 均值 |
 * |---|---|---|---|---|
 * | 文献库 | 6 | 698 | 79 | 109 |
 * | 综述 | 2 | 147 | 63 | 51.5 |
 *
 * 用 `rows × rowHeight` 算总高，无论取首行还是均值都会差出几十到两百多像素。
 * **所以给了 `height` 就按 `height` 走**，行数只决定画几条分隔线。
 *
 * ## 为什么不用 `el-skeleton`
 *
 * EP 的 `el-skeleton` 是「若干条等宽灰条」，无法表达「表头 + N 行」这种
 * 表格几何。而表格骨架的关键恰恰是几何对得上。
 *
 * ## 为什么行内画三根短条而不是一根通条
 *
 * 真实表格一行有多列（标题 / 年份 / 期刊 / 标签 / 操作）。一根通条会让人
 * 以为这是一段文字；三根不等宽短条一眼就是「若干列」。
 */
import { computed, type CSSProperties } from "vue";

const props = withDefaults(
  defineProps<{
    /** 画几条行分隔线。给了 `height`/`fill` 时只影响疏密，不影响总高 */
    rows?: number;
    /** 单行高度。仅在既没给 `height` 也没 `fill` 时生效 */
    rowHeight?: number;
    /** 表头高度（px）。列表类页面（非表格）传 0 */
    headerHeight?: number;
    /** 紧凑档：用于表格内嵌（如面板里的迷你表） */
    compact?: boolean;
    /**
     * **总高度（px）。主口径。** 传 0 = 未指定。
     *
     * 取值方法：DevTools 里量 `.el-table` 的 `getBoundingClientRect().height`，
     * 或在有数据时跑 `_工作区/_probe_rowh.mjs`。
     */
    height?: number;
    /** 撑满父容器（父容器有确定高度时用，如 flex:1 的列表容器） */
    fill?: boolean;
  }>(),
  {
    rows: 5,
    rowHeight: 44,
    headerHeight: 44,
    compact: false,
    height: 0,
    fill: false,
  },
);

/** 每行里三根短条的宽度比例。刻意不等宽 —— 等宽看起来像"三列一样长"，不真实。 */
const COLUMN_WIDTHS = [46, 18, 24];

/** 容器高度策略：height 优先，其次 fill，最后退回「表头 + 行数 × 行高」。 */
const containerStyle = computed<CSSProperties>(() => {
  if (props.height > 0) {
    // **必须带 flex-shrink: 0**：父容器多为 `display:flex; flex-direction:column`，
    // 在里面写死 height 会被当成可压缩项。实测传 698 只渲染出 591（被压掉 107）。
    return { height: `${props.height}px`, flex: "0 0 auto" };
  }
  if (props.fill) {
    // **不能写 height: 100%**：父容器高度来自 `flex: 1` 时它不是 definite height，
    // 百分比高度会解析成 0。实测只剩 4px（两条边框）。
    // 正解是让骨架自己当 flex 项去吃掉剩余空间。
    return { flex: "1 1 auto", minHeight: "0" };
  }
  return { height: `${props.headerHeight + props.rows * props.rowHeight}px`, flex: "0 0 auto" };
});

/**
 * 行高策略：给了总高就让行**均分剩余空间**（flex:1）。
 *
 * 为什么不是「固定行高 + 让最后一行多留白」：那样加载完成的瞬间，
 * 分隔线位置会整体挪一次，虽然总高对了、视觉上还是在动。
 * 均分能让分隔线落在最接近的位置。
 */
const rowStyle = computed<CSSProperties>(() => {
  if (props.height > 0 || props.fill) {
    return { flex: "1 1 0", minHeight: "0" };
  }
  return { height: `${props.rowHeight}px` };
});
</script>

<template>
  <div
    class="tskel"
    :class="{ 'tskel--compact': compact }"
    :style="containerStyle"
    aria-hidden="true"
    role="presentation"
  >
    <!-- 表头：真实表头是灰底 + 一行小字，这里用一条浅底 + 一根短条近似 -->
    <div v-if="headerHeight > 0" class="tskel__head" :style="{ height: `${headerHeight}px` }">
      <span class="tskel__bar tskel__bar--head" />
    </div>

    <div v-for="i in rows" :key="i" class="tskel__row" :style="rowStyle">
      <span
        v-for="(width, c) in COLUMN_WIDTHS"
        :key="c"
        class="tskel__bar"
        :style="{ width: `${width}%` }"
      />
    </div>
  </div>
</template>

<style scoped>
/* 骨架的底色与扫光都走 token，避免与全站两张皮。
 * `--el-skeleton-color` 由 EP 定义，`--rule` 是 v2 的墨线色 —— 两者都在，
 * 取后者更稳（EP 换版本时前者可能改名）。 */
.tskel {
  display: flex;
  flex-direction: column;
  width: 100%;
}

.tskel__head {
  display: flex;
  align-items: center;
  padding: 0 12px;
  background: var(--scia-surface-sunken, #f2f2ee);
  /* 底部一条线：真实表头下面就有这条线，骨架带上它，切换时线不动 */
  border-bottom: 1px solid var(--rule, #e2e2dc);
}

.tskel__row {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 0 12px;
  /* 行分隔线：与 el-table 的 body 行一致。少了它，加载完会"凭空多出" N 条线 */
  border-bottom: 1px solid var(--rule, #e2e2dc);
}

.tskel--compact .tskel__row {
  padding: 0 8px;
  gap: 8px;
}

/* 扫光：灰条从左到右扫过，表示"在加载"。
 * 用 background-position 而不是 opacity 呼吸 —— 呼吸看起来像"内容在闪"，
 * 扫光是业界共识的"占位"语汇。 */
.tskel__bar {
  height: 12px;
  border-radius: 0;
  background: linear-gradient(
    90deg,
    var(--rule, #e2e2dc) 25%,
    var(--scia-surface-sunken, #f2f2ee) 45%,
    var(--rule, #e2e2dc) 65%
  );
  background-size: 200% 100%;
  animation: tskel-sweep 1.4s ease-in-out infinite;
}

.tskel__bar--head {
  width: 22%;
  height: 10px;
}

.tskel--compact .tskel__bar {
  height: 10px;
}

/* 尊重系统「减少动态效果」：扫光是装饰，关了不影响理解 */
@media (prefers-reduced-motion: reduce) {
  .tskel__bar {
    animation: none;
  }
}

@keyframes tskel-sweep {
  0% {
    background-position: 200% 0;
  }
  100% {
    background-position: -200% 0;
  }
}
</style>
