import { onBeforeUnmount, onMounted, ref, watch, type Ref } from "vue";

/**
 * 观测某个元素的内容宽度。
 *
 * ## 为什么不用 window.innerWidth
 *
 * 页面加了左轴（或右栏、抽屉）之后，表格可用宽度不再等于「窗口 − 常数」。
 * 用窗口宽度做断点会在同一个窗口尺寸下做出错误判断，且只在特定页面复现。
 *
 * ## 为什么用 ResizeObserver 而不是 resize 事件
 *
 * 轴折叠、侧栏收起、页签切换都不会触发 window resize，但容器宽度都会变。
 * ResizeObserver 三种情况都能覆盖。
 *
 * 返回 0 表示「还没量到」——调用方应把它当作最紧的一档，而不是最宽。
 */
export function useElementWidth(target: Ref<HTMLElement | null>): Ref<number> {
  const width = ref(0);
  let ro: ResizeObserver | null = null;

  const attach = (el: HTMLElement | null): void => {
    ro?.disconnect();
    if (el === null) {
      width.value = 0;
      return;
    }
    // 先同步取一次：ResizeObserver 首次回调是异步的，
    // 等它会让首帧按「最紧」渲染，宽屏用户会看到一次列合并的跳动。
    width.value = el.clientWidth;
    ro = new ResizeObserver((entries) => {
      const box = entries[0]?.contentRect;
      if (box) {
        width.value = Math.round(box.width);
      }
    });
    ro.observe(el);
  };

  onMounted(() => attach(target.value));
  // v-if 切换容器时重新挂载
  watch(target, (el) => attach(el));

  onBeforeUnmount(() => {
    ro?.disconnect();
    ro = null;
  });

  return width;
}
