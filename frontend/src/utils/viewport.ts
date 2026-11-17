/**
 * 视口判定：给「手机只读视图」用。
 *
 * ## 为什么不用 CSS 就够
 *
 * 纯展示的东西（隐藏一列、缩小字号）用媒体查询最省事。但这里要换的是
 * **内容结构** —— 手机上不渲染仪表盘，改渲染一份进度清单；这必须让 JS 知道。
 *
 * ## 为什么是 768
 *
 * 与 `DefaultLayout` 里侧栏改抽屉的断点保持一致。断点不一致会出现
 * 「侧栏已经收成抽屉了、内容还是三栏仪表盘」的夹缝形态（769~900 宽最容易中招）。
 *
 * ## 为什么不用 window.resize 单干
 *
 * matchMedia 在桌面浏览器里由合成器直接驱动，滚动手势、地址栏收起引起的
 * 视口高度变化不会反复触发；resize 每次都触发，用于换结构会抖。
 * 但 jsdom 没有 matchMedia，所以保留 resize 兜底 —— 让单测与老环境都能跑。
 */
import { onBeforeUnmount, onMounted, ref, type Ref } from "vue";

/** 纯判定，便于单测：给定宽度与断点，是否算窄屏 */
export function isNarrowWidth(width: number, maxWidth = 768): boolean {
  // width <= 0 说明还没测量到（隐藏标签页 / 未布局），不当作窄屏
  return width > 0 && width <= maxWidth;
}

export function useIsNarrow(maxWidth = 768): Ref<boolean> {
  const narrow = ref(false);

  const apply = (width: number): void => {
    narrow.value = isNarrowWidth(width, maxWidth);
  };

  let mql: MediaQueryList | null = null;
  let onMediaChange: (() => void) | null = null;

  onMounted(() => {
    if (typeof window === "undefined") return;

    if (typeof window.matchMedia === "function") {
      mql = window.matchMedia(`(max-width: ${maxWidth}px)`);
      narrow.value = mql.matches;
      onMediaChange = () => {
        narrow.value = mql !== null && mql.matches;
      };
      // addEventListener 在老 Safari 上不存在，退回 addListener
      if (typeof mql.addEventListener === "function") {
        mql.addEventListener("change", onMediaChange);
      } else if (typeof mql.addListener === "function") {
        mql.addListener(onMediaChange);
      }
      return;
    }

    apply(window.innerWidth);
    onMediaChange = () => apply(window.innerWidth);
    window.addEventListener("resize", onMediaChange);
  });

  onBeforeUnmount(() => {
    if (mql !== null && onMediaChange !== null) {
      if (typeof mql.removeEventListener === "function") {
        mql.removeEventListener("change", onMediaChange);
      } else if (typeof mql.removeListener === "function") {
        mql.removeListener(onMediaChange);
      }
    } else if (onMediaChange !== null && typeof window !== "undefined") {
      window.removeEventListener("resize", onMediaChange);
    }
    mql = null;
    onMediaChange = null;
  });

  return narrow;
}
