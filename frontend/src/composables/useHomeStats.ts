/**
 * 首页的统计数字与最近动态（2026-11-22 从 `HomeView.vue` 拆出）。
 *
 * ## 一次并发拉十一家
 *
 * 用 `Promise.allSettled` 而不是 `all`：某一家挂了不该让整页数字全空。
 * 每家的 page_size 只要 3 —— 多取两行不增加请求数，却足够拼出「最近动态」
 * 和「流程到哪一步」，这是整套改造里最省的一笔（时间线零新增接口）。
 *
 * ## 顺序不能动
 *
 * 结果按下标取值，所以新增接口必须**追加在末尾**（P1-3 的 `apiDocumentStats`
 * 就是这么加的）。前插会让后面所有下标错位，而且是静默错位 —— 数字会变成
 * 另一家接口的值，页面上看不出来。
 *
 * ## 接口失败时留 null 而不是 0
 *
 * 0 会被读成「真的没有」，null 显示成「—」才是「没拿到」。
 */
import { ref } from "vue";

import { apiListAchievements } from "@/api/achievements";
import { apiGraphStats } from "@/api/domain";
import { apiListIdeas } from "@/api/ideas";
import { apiDocumentStats, apiListDocuments } from "@/api/library";
import { apiListExperiments } from "@/api/experiments";
import { apiMentorInbox } from "@/api/mentor";
import { apiListPapers } from "@/api/papers";
// B6-1：综述段点灯用（只取 total）
import { apiListReviews } from "@/api/reviews";
import { apiListSubmissions } from "@/api/submissions";
import { apiTopicHistory } from "@/api/topics";
import type { Submission } from "@/types/research";
import type { RawRecord } from "@/types/home";

export interface HomeStatsOptions {
  /** 统计拉到后顺带刷新趋势图与角色指标（两者都依赖库里数据） */
  loadDocTrend: () => void;
  loadRoleStats: () => void;
}

export function useHomeStats(opts: HomeStatsOptions) {
  const { loadDocTrend, loadRoleStats } = opts;

  /* 快捷入口统计（接口已存在，仅展示，不新增后端能力） */
  const docTotal = ref<number | null>(null);
  const ideaTotal = ref<number | null>(null);
  const entityTotal = ref<number | null>(null);
  /* 流程进度用的五家计数：选题 / 实验 / 论文 / 投稿 / 成果。
   *
   * 都只取 `page_size=1` 拿 total，不拉真实数据 —— 首页只需要「有没有」，
   * 拉全量会白等几秒。接口失败时留 null（流程条该步不点亮，但不报错）。 */
  const topicTotal = ref<number | null>(null);
  const experimentTotal = ref<number | null>(null);
  /**
   * 综述篇数（B6-1）。
   *
   * 与其他五家一样只取 total。综述是成稿段的第一份产出，
   * 它的有无决定时间轴第六段点不点亮。
   */
  const reviewTotal = ref<number | null>(null);
  const paperTotal = ref<number | null>(null);
  const submissionTotal = ref<number | null>(null);
  const achievementTotal = ref<number | null>(null);
  const statsLoading = ref(false);

  /** 「我自己导入的文献数」（不是可见范围总数） */
  const mineDocTotal = ref<number | null>(null);

  /* 时间轴徽标用的两个**精确**待办数（P5-㉖）。
   *
   * 为什么不能复用上面那两次 `page_size=3` 的结果：那两次只取最近 3 条，
   * `draftPaperCount` 数的是"这 3 条里有几条是草稿"，最多 3。
   * 徽标要写「5 篇草稿待定稿」，用近似值就会长期少报 ——
   * 而**数字不准比不显示更糟**：用户会以为自己只有 3 篇没写完。
   *
   * 代价是 2 个额外请求，但 `page_size=1` 只取 total，返回体极小。 */
  const draftPaperTotal = ref<number | null>(null);
  const pendingSubmissionTotal = ref<number | null>(null);

  /** 时间线原料：各列表里抽出来的条目 */
  const rawRecords = ref<RawRecord[]>([]);

  /** 收件箱：未读留言条数 + 最近一条是谁发的 */
  const unreadFeedback = ref(0);
  const latestFeedbackFrom = ref("");

  /** 最近三条投稿里处于「在审」的那条（拿不到就当作没有，不猜） */
  const reviewingSubmission = ref<Submission | null>(null);
  /** 最近三条论文里处于「草稿」的条数 */
  const draftPaperCount = ref(0);

  async function loadStats(): Promise<void> {
    statsLoading.value = true;
    /* page_size 从 1 改成 3：多取两行不增加请求数，但足够拼出「最近动态」。
       这是这一轮改造里最省的一笔 —— 时间线零新增接口。 */
    const results = await Promise.allSettled([
      apiListDocuments({ page: 1, page_size: 3 }),
      apiListIdeas({ mine: true, page: 1, page_size: 3 }),
      apiGraphStats(),
      apiTopicHistory({ limit: 3 }),
      apiListExperiments({ page: 1, page_size: 3 }),
      apiListPapers({ page: 1, page_size: 3 }),
      apiListSubmissions({ page: 1, page_size: 3 }),
      apiListAchievements(),
      apiMentorInbox(),
      /* P1-3 追加在**末尾**：起步阶段要的是"我自己导入的文献数"（不是可见范围总数）。
         追加而不前插，前面 9 个下标保持不变，避免任何静默错位。 */
      apiDocumentStats(),
      /* P5-㉖ 继续追加在末尾（同样理由：前面下标一个都不能动）。
         只取 total，用来给时间轴的「论文 / 投稿」两段挂待办徽标。 */
      apiListPapers({ status: "drafting", page: 1, page_size: 1 }),
      apiListSubmissions({ status: "under_review", page: 1, page_size: 1 }),
      /* B6-1 追加在**最末尾**：前面 12 个下标一个都不能动。
         只取 total，给时间轴的「综述」段点灯。 */
      apiListReviews({ page: 1, page_size: 1 }),
    ]);

    const records: RawRecord[] = [];

    if (results[0].status === "fulfilled") {
      docTotal.value = results[0].value.total;
      for (const item of results[0].value.items) {
        records.push({ kind: "doc", title: item.title, at: item.created_at });
      }
    }
    if (results[9]?.status === "fulfilled") {
      mineDocTotal.value = results[9].value.mine;
    }
    if (results[10]?.status === "fulfilled") {
      draftPaperTotal.value = results[10].value.total ?? 0;
    }
    if (results[11]?.status === "fulfilled") {
      pendingSubmissionTotal.value = results[11].value.total ?? 0;
    }
    if (results[12]?.status === "fulfilled") {
      reviewTotal.value = results[12].value.total ?? 0;
    }
    if (results[1].status === "fulfilled") {
      ideaTotal.value = results[1].value.total;
      for (const item of results[1].value.items) {
        records.push({ kind: "idea", title: item.title, at: item.created_at });
      }
    }
    if (results[2].status === "fulfilled") entityTotal.value = results[2].value.entity_total;

    /* 流程进度的五个计数。两家返回结构不同：
       - 选题返回 { total_batches, batches[] }
       - 其余四家返回 { total, items[] } 或裸数组
       用可选链 + 兜底，接口变了也不会把首页打挂。 */
    if (results[3].status === "fulfilled") {
      topicTotal.value = results[3].value.total_batches ?? results[3].value.batches?.length ?? 0;
      for (const batch of results[3].value.batches ?? []) {
        // 一个批次就是一次「输入方向 → 得到 3 个方案」，合成一条动态
        records.push({ kind: "topic", title: batch.direction, at: batch.created_at });
      }
    }
    if (results[4].status === "fulfilled") {
      experimentTotal.value = results[4].value.total ?? results[4].value.items?.length ?? 0;
      for (const item of results[4].value.items ?? []) {
        records.push({ kind: "experiment", title: item.title, at: item.created_at });
      }
    }
    if (results[5].status === "fulfilled") {
      const papers = results[5].value;
      paperTotal.value = papers.total ?? papers.items?.length ?? 0;
      const items = papers.items ?? [];
      // 论文的状态值是 drafting / review / submitted / archived，没有 "draft"
      draftPaperCount.value = items.filter((item) => item.status === "drafting").length;
      for (const item of items) {
        records.push({ kind: "paper", title: item.title, at: item.created_at });
      }
    }
    if (results[6].status === "fulfilled") {
      const submissions = results[6].value;
      submissionTotal.value = submissions.total ?? submissions.items?.length ?? 0;
      const items = submissions.items ?? [];
      reviewingSubmission.value = items.find((item) => item.status === "under_review") ?? null;
      for (const item of items) {
        records.push({ kind: "submission", title: item.paper_title, at: item.created_at });
      }
    }
    // 成果接口返回裸数组（不带分页）
    if (results[7].status === "fulfilled") {
      const value: unknown = results[7].value;
      const list = Array.isArray(value) ? value : [];
      achievementTotal.value = list.length;
      for (const item of list.slice(0, 3)) {
        records.push({ kind: "achievement", title: item.title, at: item.created_at });
      }
    }
    if (results[8].status === "fulfilled") {
      const inbox = results[8].value;
      unreadFeedback.value = inbox.unread ?? 0;
      latestFeedbackFrom.value = inbox.items?.[0]?.mentor_name ?? "";
    }

    rawRecords.value = records;

    statsLoading.value = false;
    void loadDocTrend();
    void loadRoleStats();
  }
  return {
    docTotal,
    ideaTotal,
    entityTotal,
    topicTotal,
    experimentTotal,
    reviewTotal,
    paperTotal,
    submissionTotal,
    achievementTotal,
    statsLoading,
    mineDocTotal,
    rawRecords,
    unreadFeedback,
    latestFeedbackFrom,
    reviewingSubmission,
    draftPaperCount,
    draftPaperTotal,
    pendingSubmissionTotal,
    loadStats,
  };
}
