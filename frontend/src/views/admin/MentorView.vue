<script setup lang="ts">
/**
 * 导师工作台（菜单 #13）。
 *
 * 只读视图：看名下学生的科研进展（统计 + 最近记录标题），不看学生数据内容。
 * mentor 只能看到自己名下的学生；admin 能看到全部已审核会员——
 * 后端按角色返回不同范围，前端不做二次过滤，避免两处口径漂移。
 *
 * ## 2026-11-28 补的两件事（B2）
 *
 * 1. **停滞预警**：原来只有「文献/选题/实验 + 最近活动」，导师看完还得自己
 *    推三步（多久没动 → 停在哪 → 找他聊什么）。三十个学生就是九十步，
 *    于是实际上没人看。现在每行直接给出档位 + 断点句 + 建议。
 * 2. **横向对比**：组会汇报要"这五个人各自到哪了"，表格看不出比例，
 *    所以加一个只读的条形对比。
 *
 * ## 三条不能越的线
 *
 * 1. **不做分数、不做排名**。对比视图按姓名排，不按数值排——按数值排就是一张
 *    排名表，而这一页的定位是「帮导师发现需要帮助的人」，不是评优。
 * 2. **不用红色**。最高档用灰、次高档用琥珀、活跃用中性蓝，没有红黄绿评分。
 * 3. **只给事实 + 一条建议**，不给结论式评价（「这个学生不行」）。
 *    判断权在导师手上。
 */

import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";

import { apiMentorOverview, apiMentorStudentDetail } from "@/api/admin";
import {
  apiCreateMentorFeedback,
  apiDeleteMentorAttachment,
  apiDownloadMentorAttachment,
  apiListStudentFeedback,
  apiUploadMentorAttachment,
} from "@/api/mentor";
import { ApiRequestError } from "@/api/http";
import type {
  MentorAttachment,
  MentorFeedback,
  MentorFeedbackKind,
  MentorFeedbackList,
  MentorOverviewResponse,
  RecentItem,
  StudentDetailResponse,
  StudentOverview,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
import {
  ACTIVITY_LABEL,
  attentionSummary,
  progressSignal,
  sortRows,
  type ActivityLevel,
  type AttentionSummary,
  type ProgressSignal,
  type SortMode,
} from "@/utils/progress";

import EmptyState from "@/components/EmptyState.vue";
import PageShell from "@/components/PageShell.vue";

const loading = ref(false);
const error = ref("");
const data = ref<MentorOverviewResponse | null>(null);

/** 明细弹窗状态。 */
const detailVisible = ref(false);
const detailLoading = ref(false);
const detail = ref<StudentDetailResponse | null>(null);

/** 视图与排序。默认「最久没动」在前 —— 这才是导师打开这一页的目的。 */
type ViewMode = "table" | "compare";
const viewMode = ref<ViewMode>("table");
const sortMode = ref<SortMode>("stale");

const VIEW_MODES: { value: ViewMode; label: string }[] = [
  { value: "table", label: "列表" },
  { value: "compare", label: "对比" },
];

const SORT_MODES: { value: SortMode; label: string }[] = [
  { value: "stale", label: "最久没动" },
  { value: "recent", label: "最近有动静" },
  { value: "name", label: "按姓名" },
];

/**
 * 把一个学生的计数与时间算成进展信号。
 *
 * `lastRecordAt` 那一行的 `?? last_activity_at` 是**降级兜底**，不是主路径：
 * 老接口（或多实例部署里还没更新的那台）不返回 `last_record_at`，
 * 若直接传 null，就会出现「已有 12 篇文献」和「没有任何记录」同时出现在一行里。
 * 宁可退回"把登录也算活动"的旧口径（偏乐观），也不能自相矛盾。
 */
function buildSignal(row: StudentOverview): ProgressSignal {
  return progressSignal({
    counts: row,
    lastRecordAt: row.last_record_at ?? row.last_activity_at ?? null,
    lastActivityAt: row.last_activity_at ?? null,
  });
}

/** 学生 id → 信号。查表而不是每行现算，模板里要多次用到。 */
const signals = computed<Map<string, ProgressSignal>>(() => {
  const map = new Map<string, ProgressSignal>();
  for (const student of data.value?.students ?? []) {
    map.set(student.id, buildSignal(student));
  }
  return map;
});

function nameOf(row: { full_name: string | null; username: string }): string {
  return row.full_name || row.username;
}

/** 行数据 + 预算好的信号，模板里就不用反复 `signals.get(row.id)`。 */
type Row = StudentOverview & { signal: ProgressSignal };

/**
 * 排序走 `utils/progress.ts` 的 `sortRows`（纯函数，有单测）。
 *
 * 这里**不要**自己写比较器：第一版就是在这里写成 `daysOf(a) - daysOf(b)`
 * 再靠 `reverse()` 取反，结果「最久没动」实际是升序（11 天排在 60 天前面），
 * 而「最近有动静」把没有记录的学生翻到了第一行。组件里写比较器不易被测到，
 * 而这类错误只看类型与单测都发现不了，只能靠截图。
 */
const rows = computed<Row[]>(() => {
  const list = (data.value?.students ?? []).map((student) => ({
    ...student,
    name: nameOf(student),
    days: (signals.value.get(student.id) ?? buildSignal(student)).days,
    signal: signals.value.get(student.id) ?? buildSignal(student),
  }));
  return sortRows(list, sortMode.value);
});

/**
 * 顶部摘要：只报"值得主动找一次"的人。
 *
 * 聚合逻辑在 `utils/progress.ts` 的 `attentionSummary` —— 放纯函数里才能测。
 * `watch`（8~30 天）刻意不报：考试周、出差、读文献周都会落进这一档，
 * 报出来就是噪音，而噪音会训练导师忽略这条摘要。
 */
const attention = computed<AttentionSummary>(() =>
  attentionSummary(signals.value.values()),
);

/** 天数的中文说法。0 天说「今天」，别说「0 天前」。 */
function dayText(days: number): string {
  if (days <= 0) return "今天";
  if (days === 1) return "昨天";
  return `${days} 天前`;
}

/**
 * 档位中文名。
 *
 * 包一层是因为 el-table 的插槽 `row` 是 `any`，模板里直接
 * `ACTIVITY_LABEL[row.signal.level]` 会触发 TS7053（any 不能索引 Record）。
 * 也可以写 `as ActivityLevel`，但那等于在模板里做类型断言 —— 出错时静默变成 undefined。
 */
function levelLabel(level: ActivityLevel): string {
  return ACTIVITY_LABEL[level];
}

/* ---------------- 对比视图 ---------------- */

/**
 * 只比这三项。
 *
 * 文献 → IDR → 实验是「投入 → 想法 → 验证」的主线，任意两个学生之间都可比。
 * 论文/投稿/成果受课题阶段影响太大（研一没投稿很正常），放进对比会变成考核，
 * 而这一页明确不做考核。
 */
const COMPARE_METRICS = [
  { key: "document_count", label: "文献", tone: "blue" },
  { key: "idea_count", label: "研究方案", tone: "purple" },
  { key: "experiment_count", label: "实验", tone: "green" },
] as const;

/** 三组数据共用一个刻度，否则「12 篇文献」的条会比「3 个 IDR」短，读起来是错的。 */
const compareMax = computed<number>(() => {
  let max = 0;
  for (const student of data.value?.students ?? []) {
    for (const metric of COMPARE_METRICS) {
      max = Math.max(max, Number(student[metric.key] ?? 0));
    }
  }
  return Math.max(1, max);
});

const compareRows = computed(() =>
  (data.value?.students ?? [])
    // 按姓名排：按数值排就是一张排名表（见文件头第 1 条）。
    .slice()
    .sort((a, b) => nameOf(a).localeCompare(nameOf(b), "zh-CN"))
    .map((student) => ({
      id: student.id,
      name: nameOf(student),
      metrics: COMPARE_METRICS.map((metric) => {
        const value = Number(student[metric.key] ?? 0);
        return {
          key: metric.key,
          label: metric.label,
          tone: metric.tone,
          value,
          pct: Math.round((value / compareMax.value) * 100),
        };
      }),
    })),
);

/** 明细弹窗里的信号（详情接口返回的是同一个 StudentOverview）。 */
const detailSignal = computed<ProgressSignal | null>(() =>
  detail.value === null ? null : buildSignal(detail.value.student),
);

/** 状态中文名：与后端枚举逐字对齐（labels.ts 的实验状态表是旧值，别复用）。 */
const EXP_STATUS_LABELS: Record<string, string> = {
  planning: "计划中",
  running: "进行中",
  finished: "已完成",
  failed: "已作废",
};

const TOPIC_STATUS_LABELS: Record<string, string> = {
  generated: "待处理",
  exploring: "考察中",
  chosen: "已选定",
  discarded: "已放弃",
};

const statCards = computed(() => {
  const students = data.value?.students ?? [];
  const sum = (key: "document_count" | "topic_count" | "experiment_count") =>
    students.reduce((acc, s) => acc + s[key], 0);
  return [
    { label: "学生数", value: students.length },
    { label: "文献总数", value: sum("document_count") },
    { label: "选题方案总数", value: sum("topic_count") },
    { label: "实验记录总数", value: sum("experiment_count") },
  ];
});

async function load() {
  loading.value = true;
  error.value = "";
  try {
    data.value = await apiMentorOverview();
  } catch (e: unknown) {
    error.value = e instanceof ApiRequestError ? e.message : "加载失败，请稍后重试";
  } finally {
    loading.value = false;
  }
}

async function openDetail(row: StudentOverview) {
  detailVisible.value = true;
  detailLoading.value = true;
  detail.value = null;
  try {
    detail.value = await apiMentorStudentDetail(row.id);
  } catch (e: unknown) {
    // 越权或学生刚被删都返回 404；提示后关掉弹窗，列表顺手刷新
    detailVisible.value = false;
    ElMessage.warning(e instanceof ApiRequestError ? e.message : "获取明细失败");
    void load();
  } finally {
    detailLoading.value = false;
  }
}

function statusLabel(item: RecentItem, kind: "topic" | "experiment"): string {
  const map = kind === "topic" ? TOPIC_STATUS_LABELS : EXP_STATUS_LABELS;
  return (item.status && map[item.status]) || item.status || "—";
}

/* ---------------- 留言（UI-05 导师与学生交互） ---------------- */

const KINDS: { value: MentorFeedbackKind; label: string; hint: string }[] = [
  { value: "advice", label: "指导意见", hint: "看进展后给的评价或建议" },
  { value: "task", label: "待办事项", hint: "要求学生在某件事上推进，学生可标记已办" },
];

const feedbackVisible = ref(false);
const feedbackTarget = ref<StudentOverview | null>(null);
const feedbackList = ref<MentorFeedbackList | null>(null);
const feedbackLoading = ref(false);
const feedbackSending = ref(false);
const draftKind = ref<MentorFeedbackKind>("advice");
const draftContent = ref("");

/** 附件大小显示：导师主要看「是不是个大文件」，不用精确到字节。 */
function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** 统一错误文案：后端给了业务 message 就直接用，否则给兜底。 */
function reasonOf(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

/** 上传附件到指定留言，成功后刷新列表。 */
async function uploadAttachment(feedbackId: string, uploadFile: { raw?: File }): Promise<void> {
  const file = uploadFile.raw;
  if (!file) return;
  try {
    await apiUploadMentorAttachment(feedbackId, file);
    ElMessage.success(`已上传 ${file.name}`);
    await reloadFeedback();
  } catch (error) {
    // 后端对超大 / 超量 / 空文件都给了明确错误码，这里直接透传 message
    ElMessage.error(reasonOf(error, "上传失败"));
  }
}

async function downloadAttachment(att: MentorAttachment): Promise<void> {
  try {
    await apiDownloadMentorAttachment(att);
  } catch (error) {
    ElMessage.error(reasonOf(error, "下载失败"));
  }
}

async function removeAttachment(att: MentorAttachment): Promise<void> {
  try {
    await apiDeleteMentorAttachment(att.id);
    ElMessage.success("已删除");
    await reloadFeedback();
  } catch (error) {
    ElMessage.error(reasonOf(error, "删除失败"));
  }
}

const feedbackCounts = computed(() => {
  const list = feedbackList.value;
  if (!list) return { total: 0, pending: 0 };
  return { total: list.total, pending: list.pending };
});

async function openFeedback(row: StudentOverview) {
  feedbackTarget.value = row;
  feedbackVisible.value = true;
  draftContent.value = "";
  draftKind.value = "advice";
  feedbackList.value = null;
  await reloadFeedback();
}

async function reloadFeedback() {
  if (!feedbackTarget.value) return;
  feedbackLoading.value = true;
  try {
    feedbackList.value = await apiListStudentFeedback(feedbackTarget.value.id);
  } catch (e: unknown) {
    feedbackVisible.value = false;
    ElMessage.warning(e instanceof ApiRequestError ? e.message : "读取留言失败");
  } finally {
    feedbackLoading.value = false;
  }
}

async function sendFeedback() {
  const content = draftContent.value.trim();
  if (!feedbackTarget.value || !content) {
    ElMessage.warning("先写点内容再发");
    return;
  }
  feedbackSending.value = true;
  try {
    await apiCreateMentorFeedback(feedbackTarget.value.id, {
      kind: draftKind.value,
      content,
    });
    draftContent.value = "";
    ElMessage.success("已发给学生，学生在「导师留言」里能看到");
    await reloadFeedback();
  } catch (e: unknown) {
    ElMessage.error(e instanceof ApiRequestError ? e.message : "发送失败");
  } finally {
    feedbackSending.value = false;
  }
}

/** 状态中文与颜色：学生「已办」才是绿色，未读单独标。 */
function feedbackState(item: MentorFeedback): { text: string; type: "info" | "warning" | "success" } {
  if (item.status === "done") return { text: "学生已办", type: "success" };
  if (!item.read_at) return { text: "未读", type: "warning" };
  return { text: "已读未办", type: "info" };
}

onMounted(load);
</script>

<template>
  <el-card class="admin-page mentor-view">
    <!-- 页头由 PageShell 渲染（B2-3）。
         右侧两组 radio 是**视图与排序切换**（导航语义，走 actions-extra，永远直接可见）；
         「刷新」才是操作（走 actions）。混进 actions 会让切换器被收进「更多」下拉 ——
         那等于把最常用的两个开关藏起来。 -->
    <PageShell
      title="导师工作台"
      hint="谁需要找他聊一次：按多久没有新记录、停在哪一段判断，不排名不评分"
      :actions="[{ key: 'refresh', label: '刷新', onClick: load }]"
    >
      <template #actions-extra>
        <el-radio-group v-model="viewMode" size="small" aria-label="视图切换">
          <el-radio-button v-for="mode in VIEW_MODES" :key="mode.value" :value="mode.value">
            {{ mode.label }}
          </el-radio-button>
        </el-radio-group>
        <el-radio-group
          v-if="viewMode === 'table'"
          v-model="sortMode"
          size="small"
          aria-label="排序方式"
        >
          <el-radio-button v-for="mode in SORT_MODES" :key="mode.value" :value="mode.value">
            {{ mode.label }}
          </el-radio-button>
        </el-radio-group>
      </template>
    </PageShell>

    <div v-if="error" class="mentor-view__error">{{ error }}</div>

    <div v-else-if="data" class="mentor-view__body">
      <!-- 顶部统计卡：纯数字，不做图表动画（需求方原话「简单表格呈现」） -->
      <div class="mentor-view__stats">
        <div v-for="card in statCards" :key="card.label" class="stat-card">
          <span class="stat-card__num">{{ card.value }}</span>
          <span class="stat-card__label">{{ card.label }}</span>
        </div>
      </div>

      <!-- 摘要只说"值得主动找一次"的人。没有就整条不出现 ——
           写「全部学生都正常」会让导师误以为系统检查过内容，而它只看有没有记录。 -->
      <p v-if="attention.text" class="mentor-view__attention">{{ attention.text }}</p>

      <EmptyState
        v-if="data.students.length === 0"
        title="还没有学生"
        description="管理员在「会员审核」里给会员指定导师后，这里会显示学生的科研进展。"
      />

      <!-- 对比视图：组会汇报用。按姓名排，不按数值排（见文件头） -->
      <div v-else-if="viewMode === 'compare'" class="mentor-cmp">
        <div class="mentor-cmp__legend">
          <span v-for="metric in COMPARE_METRICS" :key="metric.key" class="mentor-cmp__legend-item">
            <i class="mentor-cmp__swatch" :class="`mentor-cmp__swatch--${metric.tone}`" />
            {{ metric.label }}
          </span>
          <span class="mentor-view__muted">
            只比这三项：文献 → IDR → 实验是「投入 → 想法 → 验证」的主线；
            论文 / 投稿 / 成果受课题阶段影响大，放进对比会变成考核。
          </span>
        </div>
        <ul class="mentor-cmp__list">
          <li v-for="row in compareRows" :key="row.id" class="mentor-cmp__row">
            <span class="mentor-cmp__name">{{ row.name }}</span>
            <div class="mentor-cmp__metrics">
              <div v-for="cell in row.metrics" :key="cell.key" class="mentor-cmp__metric">
                <span class="mentor-cmp__label">{{ cell.label }}</span>
                <span class="mentor-cmp__track">
                  <span
                    v-if="cell.value > 0"
                    class="mentor-cmp__fill"
                    :class="`mentor-cmp__fill--${cell.tone}`"
                    :style="{ width: `${cell.pct}%` }"
                  />
                </span>
                <span class="mentor-cmp__num">{{ cell.value }}</span>
              </div>
            </div>
          </li>
        </ul>
      </div>

      <el-table
        v-else
        v-loading="loading"
        :data="rows"
        class="mentor-view__table"
        height="100%"
      >
        <!-- 空态（L3-4）：原来落回 EP 默认的「暂无数据」——
             那句话说不出"为什么空、接下来干什么"。
             导师这一页空着的唯一原因是名下还没分配学生，
             所以文案直接指到下一步（找管理员分配），而不是描述"空"。 -->
        <template #empty>
          <EmptyState
            compact
            tone="inbox"
            description="名下还没有学生"
            hint="学生的分配由管理员在「会员审核」里完成。分配之后，这里会按最近记录时间排出每个人的进展。"
          />
        </template>
        <el-table-column label="学生" min-width="170">
          <template #default="{ row }">
            <span class="mentor-view__name">{{ row.full_name || row.username }}</span>
            <span class="mentor-view__email">{{ row.email }}</span>
          </template>
        </el-table-column>
        <!-- 「角色」列已删除（2026-11-26 P3-㉓）。

             删除依据分两个视角，别混为一谈 —— 这张表 `admin` 与 `mentor` 都能进
             （见 DefaultLayout 的 `/admin/mentor` 允许角色）：

             - **admin 视角**：`mentor_view.py` 的 `_visible_students` 里
               `where(User.role == member)` 是**代码保证**，该列必然只有「会员」。
             - **mentor 视角**：只过滤 `mentor_id`，**没有 role 约束** ——
               「全是会员」是数据约定，不是代码保证。

             所以"恒定 = 0 信息"只在 admin 视角严格成立；mentor 视角靠的是
             「被指派 mentor_id 的都是学生」这个事实。删列仍然对：真出现非 member
             挂在某导师名下，那是数据问题，该在后端修，不该靠一张表的一列去暴露。

             顺带：这一列也是「会员」这个词出现在导师眼前的唯一位置。

             90px 由表格按 min-width 自动分配给其余列。 -->
        <!-- 进展列：档位 + 断点句。这是这一页唯一"替导师想了一步"的地方，
             所以每一句都必须可核对（「已有 12 篇文献，选题还没开始」），
             不能写成评价（「进度落后」）。 -->
        <el-table-column label="进展" min-width="250">
          <template #default="{ row }">
            <span class="sig__pill" :class="`sig__pill--${row.signal.level}`">
              <i class="sig__dot" />
              {{ levelLabel(row.signal.level) }}
              <template v-if="row.signal.days !== null">
                · {{ dayText(row.signal.days) }}
              </template>
            </span>
            <span class="sig__hint">{{ row.signal.hint }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="document_count" label="文献" width="64" align="right" />
        <el-table-column prop="topic_count" label="选题" width="64" align="right" />
        <el-table-column prop="experiment_count" label="实验" width="64" align="right" />
        <!-- 「最近记录」用 last_record_at（不含登录）：和上一列的档位同一口径。
             原列叫「最近活动」、用的是 last_activity_at，两列并排会出现
             「最近活动 今天 / 41 天没有新记录」这种看着自相矛盾的行。 -->
        <el-table-column label="最近记录" width="150">
          <template #default="{ row }">
            <span v-if="row.last_record_at">{{ formatDateTime(row.last_record_at) }}</span>
            <!-- 只有接口**明确说**「没有产出记录」（`null`）时才敢写「仅登录过」。
                 老后端不返回这个字段（`undefined`）时写「—」：那时候我们确实不知道，
                 而「仅登录过」是一句断言 —— 显示未知比显示假事实好。 -->
            <span v-else-if="row.last_record_at === null && row.last_activity_at" class="mentor-view__muted">
              仅登录过
            </span>
            <span v-else-if="row.last_record_at === null" class="mentor-view__muted">暂无</span>
            <span v-else class="mentor-view__muted" title="接口未返回该字段，重启后端后可见">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row as StudentOverview)">
              查看明细
            </el-button>
            <el-button link type="primary" @click="openFeedback(row as StudentOverview)">
              留言
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 明细弹窗：统计在顶部，三类最近记录各一组 -->
    <el-dialog
      v-model="detailVisible"
      :title="detail ? `${detail.student.full_name || detail.student.username} 的科研明细` : '学生明细'"
      width="min(92%, 680px)"
    >
      <div v-loading="detailLoading" class="mentor-detail">
        <template v-if="detail">
          <div class="mentor-detail__stats">
            <span>文献 <b>{{ detail.student.document_count }}</b></span>
            <span>选题 <b>{{ detail.student.topic_count }}</b></span>
            <span>实验 <b>{{ detail.student.experiment_count }}</b></span>
            <span class="mentor-view__muted">
              最近记录：{{
                detail.student.last_record_at
                  ? formatDateTime(detail.student.last_record_at)
                  : detail.student.last_record_at === null
                    ? "暂无"
                    : "—"
              }}
            </span>
          </div>

          <!-- 进展判断：事实一句 + 建议一句，分开写。
               混成一句，导师就没法只信事实、自己下判断。 -->
          <div v-if="detailSignal" class="mentor-detail__signal">
            <span class="sig__pill" :class="`sig__pill--${detailSignal.level}`">
              <i class="sig__dot" />
              {{ levelLabel(detailSignal.level) }}
              <template v-if="detailSignal.days !== null"> · {{ dayText(detailSignal.days) }}</template>
            </span>
            <div class="mentor-detail__signal-text">
              <p class="mentor-detail__signal-hint">
                {{ detailSignal.hint }}
                <!-- 段数只在"有断点"时补：八段全满时 hint 已经写了「八段都有记录」，
                     再补一句「已有 8 段有记录」就是同一句话说两遍。 -->
                <span v-if="detailSignal.breakStage" class="mentor-view__muted">
                  （八段里已有 {{ detailSignal.doneCount }} 段有记录）
                </span>
              </p>
              <p v-if="detailSignal.suggest" class="mentor-view__muted">
                可以聊：{{ detailSignal.suggest }}
              </p>
            </div>
          </div>

          <section
            v-for="group in [
              { key: 'documents', title: '最近文献', items: detail.recent_documents, statusOf: null },
              { key: 'topics', title: '最近选题方案', items: detail.recent_topics, statusOf: 'topic' },
              { key: 'experiments', title: '最近实验记录', items: detail.recent_experiments, statusOf: 'experiment' },
            ] as const"
            :key="group.key"
            class="mentor-detail__section"
          >
            <h4 class="mentor-detail__subtitle">{{ group.title }}</h4>
            <p v-if="group.items.length === 0" class="mentor-view__muted">暂无记录</p>
            <ul v-else class="mentor-detail__list">
              <li v-for="item in group.items" :key="item.id">
                <span class="mentor-detail__item-title">{{ item.title }}</span>
                <el-tag
                  v-if="group.statusOf && item.status"
                  size="small"
                  type="info"
                  class="mentor-detail__tag"
                >
                  {{ statusLabel(item, group.statusOf) }}
                </el-tag>
                <span class="mentor-view__muted mentor-detail__time">
                  {{ formatDateTime(item.created_at) }}
                </span>
              </li>
            </ul>
          </section>
        </template>
      </div>
    </el-dialog>

    <!-- 留言弹窗：上面写新的，下面是这个学生的历史留言 -->
    <el-dialog
      v-model="feedbackVisible"
      :title="feedbackTarget ? `给 ${feedbackTarget.full_name || feedbackTarget.username} 留言` : '留言'"
      width="620px"
    >
      <div class="mentor-fb">
        <div class="mentor-fb__compose">
          <el-radio-group v-model="draftKind" size="small">
            <el-radio-button v-for="k in KINDS" :key="k.value" :value="k.value">
              {{ k.label }}
            </el-radio-button>
          </el-radio-group>
          <p class="mentor-fb__hint">
            {{ KINDS.find((k) => k.value === draftKind)?.hint }}
          </p>
          <el-input
            v-model="draftContent"
            type="textarea"
            :rows="3"
            maxlength="2000"
            show-word-limit
            placeholder="例如：实验部分只做了 3 组，补到 6 组再写结论；结果里的致密度数值请和文献对齐。"
          />
          <div class="mentor-fb__actions">
            <el-button
              type="primary"
              :loading="feedbackSending"
              :disabled="!draftContent.trim()"
              @click="sendFeedback"
            >
              发送给学生
            </el-button>
          </div>
        </div>

        <div class="mentor-fb__history" v-loading="feedbackLoading">
          <h4 class="mentor-fb__subtitle">
            历史留言
            <span v-if="feedbackList" class="mentor-view__muted">
              共 {{ feedbackCounts.total }} 条，未办 {{ feedbackCounts.pending }} 条
            </span>
          </h4>
          <p v-if="feedbackList && feedbackList.items.length === 0" class="mentor-view__muted">
            还没有留言。学生端会在「导师留言」里看到你写的内容。
          </p>
          <ul v-else-if="feedbackList" class="mentor-fb__list">
            <li v-for="item in feedbackList.items" :key="item.id">
              <div class="mentor-fb__meta">
                <el-tag size="small" :type="item.kind === 'task' ? 'warning' : 'info'">
                  {{ item.kind === "task" ? "待办" : "指导意见" }}
                </el-tag>
                <el-tag size="small" :type="feedbackState(item).type">
                  {{ feedbackState(item).text }}
                </el-tag>
                <span class="mentor-view__muted">{{ formatDateTime(item.created_at) }}</span>
              </div>
              <p class="mentor-fb__content">{{ item.content }}</p>

              <!-- 附件：导师发的资料 + 学生交的作业。
                   没有这块，「沟通」就只能传文字，学生交作业还得靠微信。 -->
              <div v-if="item.attachments.length > 0" class="mentor-fb__files">
                <div
                  v-for="att in item.attachments"
                  :key="att.id"
                  class="mentor-fb__file"
                >
                  <el-tag size="small" :type="att.side === 'mentor' ? 'primary' : 'success'">
                    {{ att.side === "mentor" ? "导师资料" : "学生作业" }}
                  </el-tag>
                  <button type="button" class="mentor-fb__file-name" @click="downloadAttachment(att)">
                    {{ att.file_name }}
                  </button>
                  <span class="mentor-view__muted">{{ formatSize(att.file_size) }}</span>
                  <!-- 只有自己传的才给删除入口。学生作业不给删 ——
                       导师删掉学生的提交会让学生以为没交上。 -->
                  <el-button
                    v-if="att.side === 'mentor'"
                    size="small"
                    text
                    type="danger"
                    @click="removeAttachment(att)"
                  >
                    删除
                  </el-button>
                </div>
              </div>

              <!-- 导师上传入口：只在这一条上操作，不提供「给所有留言传」 -->
              <div class="mentor-fb__upload">
                <el-upload
                  :auto-upload="false"
                  :show-file-list="false"
                  :on-change="(f) => uploadAttachment(item.id, f)"
                >
                  <el-button size="small" text type="primary">+ 传文件</el-button>
                </el-upload>
              </div>

              <!-- 学生回话：让导师看得到「他说了什么」。
                   没有这条展示，学生的回复就等于写进了黑洞，
                   「师生沟通」仍然只有一半。 -->
              <div v-if="item.student_reply" class="mentor-fb__reply">
                <div class="mentor-fb__reply-head">
                  <span class="mentor-fb__reply-label">学生回复</span>
                  <span class="mentor-view__muted">
                    {{ item.replied_at ? formatDateTime(item.replied_at) : "" }}
                  </span>
                </div>
                <p class="mentor-fb__reply-text">{{ item.student_reply }}</p>
              </div>
            </li>
          </ul>
        </div>
      </div>
    </el-dialog>
  </el-card>
</template>

<style scoped>
/* 三个管理端页面同一套骨架：撑满主区 -> 表格内部滚动 -> 页面本身不滚 */
.admin-page {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.admin-page :deep(.el-card__body) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.admin-page__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--scia-space-3) var(--scia-space-4);
}

/* 标题块至少留 320px：再窄「谁需要找他聊一次…」这句会被挤成三行。
   剩下的宽度不够时工具条整组换到下一行，而不是压着标题换行。 */
.admin-page__head-text {
  flex: 1 1 320px;
  min-width: 0;
}

.admin-page__head .page-desc {
  margin-bottom: 0;
}

.mentor-view__body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mentor-view__error {
  padding: var(--scia-space-3) var(--scia-space-4);
  border-radius: var(--scia-radius-card);
  background: var(--el-fill-color-light);
  color: var(--el-color-danger);
  font-size: var(--scia-fs-xs);
}

/* 头部控件组：视图切换 + 排序 + 刷新。窄屏整组换行，不去挤标题。 */
.mentor-view__tools {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--scia-space-2);
}

/* 关注摘要：琥珀色是"提个醒"，不是报警 —— 一个月没动静有正当理由（考试周、
   换课题）。所以这里没有红色，也没有感叹号图标。 */
.mentor-view__attention {
  flex: none;
  margin: 0 0 var(--scia-space-3);
  padding: var(--scia-space-2) var(--scia-space-3);
  border: 1px solid var(--scia-tone-amber-border);
  border-radius: var(--scia-radius);
  background: var(--scia-tone-amber-bg);
  color: var(--scia-tone-amber-dark);
  font-size: var(--scia-fs-xs);
}

/* ---- 进展信号 ---- */
.sig__pill {
  display: inline-flex;
  align-items: center;
  gap: var(--scia-space-1);
  padding: 0 var(--scia-space-2);
  border-radius: 999px;
  font-size: var(--scia-fs-2xs);
  line-height: 18px;
  white-space: nowrap;
}

.sig__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

/* 四档只有色相与明度差异，没有红黄绿三色评分：
   活跃=中性蓝，放缓=琥珀，久未推进=灰，尚无记录=描边灰。 */
.sig__pill--active {
  background: var(--scia-tone-blue-bg);
  color: var(--scia-tone-blue-fg);
}

.sig__pill--watch {
  background: var(--scia-tone-amber-bg);
  color: var(--scia-tone-amber-fg);
}

.sig__pill--idle {
  background: var(--el-fill-color);
  color: var(--scia-text-muted);
}

.sig__pill--empty {
  background: transparent;
  color: var(--scia-text-muted);
  box-shadow: inset 0 0 0 1px var(--el-border-color-lighter);
}

.sig__hint {
  display: block;
  margin-top: var(--scia-space-1);
  font-size: var(--scia-fs-xs);
  line-height: 1.5;
  color: var(--scia-text-body);
  /* 不截断：「停在哪一段」是这一列的全部价值，宁可换行也不要省略号 */
  overflow-wrap: anywhere;
}

/* ---- 对比视图 ---- */
.mentor-cmp {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mentor-cmp__legend {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--scia-space-3);
  padding-bottom: var(--scia-space-2);
  margin-bottom: var(--scia-space-1);
  border-bottom: 1px solid var(--el-border-color-lighter);
  font-size: var(--scia-fs-xs);
}

.mentor-cmp__legend-item {
  display: inline-flex;
  align-items: center;
  gap: var(--scia-space-1);
  color: var(--scia-text-body);
}

.mentor-cmp__swatch {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}

.mentor-cmp__swatch--blue {
  background: var(--scia-tone-blue-fg);
}

.mentor-cmp__swatch--purple {
  background: var(--scia-tone-purple-fg);
}

.mentor-cmp__swatch--green {
  background: var(--scia-tone-green-fg);
}

.mentor-cmp__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  list-style: none;
  margin: 0;
  padding: 0;
}

.mentor-cmp__row {
  display: grid;
  grid-template-columns: 140px 1fr;
  gap: var(--scia-space-4);
  align-items: center;
  padding: var(--scia-space-2) 0;
  border-bottom: 1px dashed var(--el-border-color-lighter);
}

.mentor-cmp__row:last-child {
  border-bottom: none;
}

.mentor-cmp__name {
  font-size: var(--scia-fs-xs);
  font-weight: 550;
  color: var(--scia-text-title);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mentor-cmp__metrics {
  display: grid;
  gap: var(--scia-space-1);
}

.mentor-cmp__metric {
  display: grid;
  grid-template-columns: 36px 1fr 40px;
  gap: var(--scia-space-2);
  align-items: center;
  font-size: var(--scia-fs-2xs);
}

.mentor-cmp__label {
  color: var(--scia-text-muted);
}

/* 轨道用 8px + 全圆角：条本身要细，否则十个学生会变成一堵色块墙 */
.mentor-cmp__track {
  height: 8px;
  border-radius: 999px;
  background: var(--el-fill-color);
  overflow: hidden;
}

.mentor-cmp__fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  /* 非零值至少留 3px：数据倾斜时（197 vs 1），线性比例会把 1 压成 0 像素，
     看上去和「一条都没有」完全一样 —— 而这两件事对导师的意义相反。 */
  min-width: 3px;
}

.mentor-cmp__fill--blue {
  background: var(--scia-tone-blue-fg);
}

.mentor-cmp__fill--purple {
  background: var(--scia-tone-purple-fg);
}

.mentor-cmp__fill--green {
  background: var(--scia-tone-green-fg);
}

.mentor-cmp__num {
  text-align: right;
  color: var(--scia-text-body);
  font-variant-numeric: tabular-nums;
}

.mentor-view__stats {
  flex: none;
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: var(--scia-space-3);
  margin-bottom: var(--scia-space-4);
}

.stat-card {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-1);
  padding: var(--scia-space-3) var(--scia-space-4);
  border: 1px solid var(--scia-border, var(--el-border-color-lighter));
  border-radius: var(--scia-radius-card);
}

.stat-card__num {
  font-size: var(--scia-fs-xxl);
  font-weight: 600;
  line-height: var(--scia-lh-tight);
  color: var(--scia-text-title);
}

.stat-card__label {
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

/* 表格吃掉剩余高度，滚动只发生在表格内部 */
.mentor-view__table {
  flex: 1;
  min-height: 0;
}

.mentor-view__name {
  display: block;
  font-weight: 550;
  color: var(--scia-text-title);
}

.mentor-view__email {
  display: block;
  font-size: var(--scia-fs-xs);
  color: var(--scia-text-muted);
}

.mentor-view__muted {
  color: var(--scia-text-muted);
  font-size: var(--scia-fs-xs);
}

.mentor-detail__stats {
  display: flex;
  flex-wrap: wrap;
  gap: var(--scia-space-3);
  padding: var(--scia-space-3);
  margin-bottom: var(--scia-space-4);
  border-radius: var(--scia-radius-card);
  background: var(--el-fill-color-lighter);
  font-size: var(--scia-fs-xs);
}

.mentor-detail__stats b {
  font-size: var(--scia-fs-lg);
  color: var(--scia-text-title);
}

/* 明细里的进展判断：左边档位，右边两句（事实 / 建议） */
.mentor-detail__signal {
  display: flex;
  align-items: flex-start;
  gap: var(--scia-space-2);
  margin-bottom: var(--scia-space-4);
}

.mentor-detail__signal-text p {
  margin: 0;
  font-size: var(--scia-fs-xs);
  line-height: 1.6;
}

.mentor-detail__signal-hint {
  color: var(--scia-text-body);
}

.mentor-detail__section {
  margin-bottom: var(--scia-space-4);
}

.mentor-detail__subtitle {
  margin: 0 0 var(--scia-space-2);
  font-size: var(--scia-fs-md);
  color: var(--scia-text-title);
}

.mentor-detail__list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.mentor-detail__list li {
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  padding: var(--scia-space-2) 0;
  border-bottom: 1px dashed var(--el-border-color-lighter);
  font-size: var(--scia-fs-xs);
}

.mentor-detail__list li:last-child {
  border-bottom: none;
}

.mentor-detail__item-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--scia-text-body);
}

.mentor-detail__tag {
  flex: none;
}

.mentor-detail__time {
  flex: none;
}

@media (max-width: 768px) {
  .admin-page__head {
    flex-wrap: wrap;
  }

  .admin-page__head .page-desc {
    font-size: var(--scia-fs-xs);
  }

  .mentor-view__tools {
    width: 100%;
  }

  .mentor-view__stats {
    grid-template-columns: repeat(2, 1fr);
  }

  /* 对比视图窄屏改成上下排：140px 姓名列 + 三条 bar 在 375px 上放不下 */
  .mentor-cmp__row {
    grid-template-columns: 1fr;
    gap: var(--scia-space-1);
  }
}

/* ---- 留言弹窗 ---- */
.mentor-fb__compose {
  padding-bottom: 14px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.mentor-fb__hint {
  margin: 6px 0 8px;
  font-size: 11.5px;
  color: var(--el-text-color-secondary);
}

.mentor-fb__actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}

.mentor-fb__history {
  margin-top: 14px;
  max-height: 260px;
  overflow-y: auto;
}

.mentor-fb__subtitle {
  margin: 0 0 8px;
  font-size: 13.5px;
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.mentor-fb__list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.mentor-fb__list li {
  padding: 8px 0;
  border-bottom: 1px dashed var(--el-border-color-lighter);
}

.mentor-fb__list li:last-child {
  border-bottom: none;
}

.mentor-fb__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}

.mentor-fb__content {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

/* 附件区：一行一个文件，标签区分来源，文件名可点（下载）。
   不放缩略图 —— 留言附件多是 doc/md/pdf，缩略图既不通用又占高。 */
.mentor-fb__files {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 8px 0 2px;
}

.mentor-fb__file {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
}

.mentor-fb__file-name {
  padding: 0;
  border: none;
  background: none;
  color: var(--el-color-primary);
  font-size: 11.5px;
  cursor: pointer;
  text-align: left;
}

.mentor-fb__file-name:hover {
  text-decoration: underline;
}

.mentor-fb__upload {
  margin-top: 6px;
}

/* 学生回复：与导师那句用左侧竖线 + 淡底分开。
   论文写作里「引用 vs 本人观点」也是这个区分方式，读起来最省力。 */
.mentor-fb__reply {
  margin: 6px 0 0;
  padding: 6px 0 6px 10px;
  border-left: 2px solid var(--scia-tone-green-fg);
  background: var(--scia-tone-green-bg);
  border-radius: var(--r-0, 0);
}

.mentor-fb__reply-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 3px;
}

.mentor-fb__reply-label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-tone-green-fg);
}

.mentor-fb__reply-text {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--scia-text-body, #4e5969);
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
