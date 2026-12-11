<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";

import { ApiRequestError } from "@/api/http";
import { storeToRefs } from "pinia";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { registerHotkey } from "@/composables/useHotkeys";
import { useRoute, useRouter } from "vue-router";

import {
  apiDownloadMentorAttachment,
  apiMarkInboxReadAll,
  apiMentorInbox,
  apiReplyMentorFeedback,
  apiUpdateMentorFeedback,
  apiUploadMentorAttachment,
} from "@/api/mentor";
import { ROLE_LABELS, STATUS_LABELS } from "@/constants/labels";
import { apiListIdeas } from "@/api/ideas";
import { apiDocumentStats } from "@/api/library";
import ActivityDrawer from "@/components/ActivityDrawer.vue";
import GlobalSearchPalette from "@/components/GlobalSearchPalette.vue";
import JobFloat from "@/components/JobFloat.vue";
import ProjectSwitcher from "@/components/ProjectSwitcher.vue";
import { recordPageVisit } from "@/utils/recentVisits";
import { useJobCenter } from "@/composables/useJobCenter";
import { useAuthStore } from "@/stores/auth";
import type { MentorAttachment, MentorFeedback, MentorFeedbackList } from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { SEED_DISMISS_KEY, resolveSeedStage, type SeedStage } from "@/utils/seedStage";
import { useIsNarrow } from "@/utils/viewport";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const { user } = storeToRefs(auth);

const activeMenu = computed<string>(() => route.path);

/* ---- 窄屏侧栏（≤768px）----
   原来窄屏只是把侧栏从 216px 缩到 180px，390 宽下仍占 46%，
   等于把正文挤成一条缝。改成抽屉：默认移出屏幕，点汉堡滑出，选完页面自动收起。
   桌面端完全不受影响（CSS 媒体查询里才生效）。 */
const navOpen = ref(false);

/**
 * 起步线的上次拉取时间。换页时刷新，但不允许每点一下都打两个请求。
 *
 * **必须声明在下面那个 `watch(..., { immediate: true })` 之前。**
 * `loadSeed` 是函数声明、会被提升，但它体内的 `seedFetchedAt` 是 `let` ——
 * watch 的 immediate 回调在 setup 期间就执行，那时 `let` 还在 TDZ：
 *
 * ```
 * ReferenceError: Cannot access 'seedFetchedAt' before initialization
 * ```
 *
 * 这个错误只落在全局「未处理的 Promise 拒绝」里，界面照常渲染
 * （起步线是锦上添花，为空也不报错），所以从 B2-1 起一直静默存在：
 * 每次换页往控制台丢一条 error，而**真正的问题会被它淹掉**。
 * 2026-12-05 做 B3-13 的浏览器验收（要求控制台干净）时才发现。
 */
let seedFetchedAt = 0;

function closeNav(): void {
  navOpen.value = false;
}

/* 窄屏（≤768）：顶栏标一个「只读」。
 *
 * 为什么不在页面里再加一条提示条：`.layout__main` 里的页面根容器都写
 * `height:100%`，多一条 32px 的横条就会把每页往下顶 32px —— 这正是
 * 11-15 那次「隐形滚动条」的成因。顶栏本来就 64px，塞一枚 16px 高的标签
 * 不占任何页面高度，三端共用。
 */
const isNarrow = useIsNarrow(768);

/* ---------------- 起步线（P2-1） ----------------
 *
 * 新账号进来 11 个菜单全是空态，最伤人的不是「没数据」，而是
 * 「这是给我用的吗」。这里在顶栏放一条随真实内容变化的下一步：
 *
 *   一篇都没有 → 第 1 步 从第一篇文献开始（去文献库）
 *   有文献无 IDR → 第 2 步 已有 N 篇文献，去读第一篇（去阅读器）
 *   有 IDR      → 不出现（起步结束）
 *
 * ## 为什么放顶栏而不是页面里
 *
 * 「所有页都要看见」是这项需求的核心。放页面里就得改 11 个页面，
 * 而且每个页面都要重新决定位置；放顶栏一处声明，11 个页面同时有了，
 * 且不占任何页面高度（1280×800 零滚动的约束还在）。
 *
 * ## 为什么首页不显示
 *
 * 首页已经有两个回答「下一步做什么」的东西（位置指示器 + 今天三件事）。
 * 第三条会让首屏出现三个指向同一件事的入口，反而不知道该点哪个。
 *
 * ## 为什么计数只算「我导入的」
 *
 * 演示库有 81 篇 team + 3 篇 public，按可见范围算，一个什么都没做的新号
 * 一进来就是 85 篇 —— 起步提示永远不会出现，而它只在该出现时有用。
 */
const seedStage = ref<SeedStage | null>(null);
const seedDismissed = ref<string>("");

async function loadSeed(force = false): Promise<void> {
  if (auth.user?.role !== "member") {
    seedStage.value = null;
    return;
  }
  if (!force && Date.now() - seedFetchedAt < 5_000) {
    return;
  }
  seedFetchedAt = Date.now();

  // 两个都失败也不报错：起步线是锦上添花，不能因为它让顶栏出错
  const [docs, ideas] = await Promise.allSettled([
    apiDocumentStats(),
    apiListIdeas({ mine: true, page: 1, page_size: 1 }),
  ]);

  seedStage.value = resolveSeedStage({
    mineDocs: docs.status === "fulfilled" ? docs.value.mine : null,
    mineIdeas: ideas.status === "fulfilled" ? ideas.value.total : null,
  });
}

/** 收起：按阶段记，这个阶段收起了下个阶段还要再出现一次 */
function dismissSeed(): void {
  if (seedStage.value === null) return;
  seedDismissed.value = seedStage.value.key;
  try {
    window.localStorage.setItem(SEED_DISMISS_KEY, seedDismissed.value);
  } catch {
    // 隐私模式：本次会话内仍然生效
  }
}

const showSeed = computed<boolean>(() => {
  if (seedStage.value === null) return false;
  if (seedDismissed.value === seedStage.value.key) return false;
  // 首页自己有两个「下一步」，不叠加第三条
  return route.path !== "/";
});

function goSeed(): void {
  if (seedStage.value === null) return;
  void router.push(seedStage.value.to);
}

/* ---------------- 换页副作用 ----------------
 *
 * ⚠️ 这段**必须放在 `seedStage` / `seedDismissed` 的声明之后**。
 *
 * `watch(..., { immediate: true })` 的回调在 setup 期间**同步执行一次**，
 * 它调 `loadSeed()`，而 `loadSeed` 体内第一句就是 `seedStage.value = null`。
 * 如果这段写得比那两个 ref 早，就会抛：
 *
 *     ReferenceError: Cannot access 'seedStage' before initialization
 *
 * 这个错误只落在「未处理的 Promise 拒绝」里，界面照常渲染（起步线是锦上添花），
 * 所以静默了很多天 —— 2026-12-07 做全站界面体检、打开 admin 三页时才抓到。
 *
 * 为什么只在 admin 出现：`loadSeed` 第一句是
 * `if (auth.user?.role !== "member") { seedStage.value = null; return; }`
 * —— 学生走的是 `seedFetchedAt` 那条（那个 `let` 早就声明在 watch 上面了），
 * 而**非学生角色一定会先碰 `seedStage`**。所以「学生端一直没事」掩盖了它。
 *
 * 本项目在 2026-12-05 因为同一个原因修过一次（`seedFetchedAt`），
 * 当时注释写「必须声明在 watch 之前」，但只覆盖了 `let`，漏了 `ref` ——
 * **`const ref()` 一样在 TDZ 里**。
 */
watch(
  () => route.path,
  (path) => {
    navOpen.value = false;
    // 顺手刷一次起步线：刚导入完文献回来，那句话就该从「先导入」变成「已有 1 篇」
    void loadSeed();
    // 记最近访问（B2-15）：命令面板空输入时显示它。
    // 记在这里而不是各页面 onMounted：26 页各写一遍必然漏，
    // 而「当前路径 + 标题」在 layout 里本来就是现成的。
    const title =
      typeof route.meta.title === "string" ? route.meta.title : (MENU_LABELS[path] ?? path);
    recordPageVisit(path, title);
  },
  { immediate: true },
);

/* 面包屑：基于 route.matched 自动生成，根路径显示「工作台」，末级不可点击 */
interface Crumb {
  title: string;
  path: string;
  last: boolean;
}

const breadcrumbs = computed<Crumb[]>(() => {
  const matched = route.matched.filter(
    (item) => typeof item.meta.title === "string" && item.meta.title !== "",
  );
  if (matched.length === 0) {
    return [{ title: "工作台", path: "/", last: true }];
  }
  return matched.map((item, index) => ({
    title: item.meta.title as string,
    path: item.path === "" ? "/" : item.path,
    last: index === matched.length - 1,
  }));
});

/* 头像：取姓名首字，无姓名时退回角色首字 */
const avatarText = computed<string>(() => {
  const name = auth.user?.full_name?.trim() ?? "";
  return name === "" ? "U" : name.slice(0, 1);
});

/** 上次登录时间。「从未登录」要给人话，不能显示 null。 */
const lastLoginText = computed<string>(() => {
  const at = user.value?.last_login_at;
  return at ? formatDateTime(at) : "首次登录";
});

/**
 * 头像下拉的菜单命令。现在只有「退出登录」一项，
 * 但用 command 而不是直接绑 click：以后加「个人设置」之类不用改结构。
 */
function onUserCommand(command: string): void {
  if (command === "logout") {
    handleLogout();
    return;
  }
  /* `go:` 前缀 = 跳转（B6-11）。
   *
   * ## 为什么用前缀而不是 `command === "admin-users"` 这种枚举
   *
   * 这个下拉会继续加项（导师工作台之后还有审计日志的筛选页等）。
   * 每加一项都要改 `onUserCommand` 的分支，是白改 ——
   * 用前缀的话，模板里写 `go:/path` 就够了。
   *
   * 前缀而不是直接拿 command 当路径：`logout` 也是 command，
   * 没有前缀就没法区分「跳转」与「执行动作」。 */
  if (command.startsWith("go:")) {
    void router.push(command.slice(3));
  }
}

function handleLogout(): void {
  auth.logout();
  ElMessage.success("已退出登录");
  void router.push({ name: "login" });
}

/* ---------------- 导师留言收件箱（UI-05） ----------------
   只在顶栏放一个铃铛，不新增菜单：菜单数量在文档与验收表里都是 11 项，
   为一封留言加第 12 项会连带改一堆口径，收益不值。
   未读数含「未读」与「未办」两种，任一条都值得提醒。 */
const inboxOpen = ref(false);
const inboxLoading = ref(false);
const inbox = ref<MentorFeedbackList | null>(null);

const inboxBadge = computed<number>(() => {
  const items = inbox.value?.items ?? [];
  // 同一条可能既未读又未办，取并集去重，不能用 unread + pending
  return items.filter((item) => !item.read_at || item.status === "pending").length;
});

async function loadInbox(): Promise<void> {
  try {
    inbox.value = await apiMentorInbox();
  } catch {
    // 收件箱读不到不影响主流程（后端未启动、网络抖动），静默降级为无角标
    inbox.value = null;
  }
}

async function openInbox(): Promise<void> {
  inboxOpen.value = true;
  inboxLoading.value = true;
  try {
    await loadInbox();
    // 打开即算已读：学生不用逐条点，但「已办」仍要自己点，两者是不同的事
    const unreadIds = (inbox.value?.items ?? [])
      .filter((item) => !item.read_at)
      .map((item) => item.id);
    if (unreadIds.length > 0) {
      await apiMarkInboxReadAll(unreadIds);
      await loadInbox();
    }
  } finally {
    inboxLoading.value = false;
  }
}

/* ---------------- 学生回复导师（2026-11-15） ----------------
   学长 11.13：「导师和学生之间还要做这个沟通」。
   原先只有「导师写 → 学生标已办」，学生有疑问没法问回去，是单向通知。
   现在一条留言对应一条回复，可改口、可撤回（撤回 = 传空内容）。 */
const replyEditing = ref<string | null>(null);
const replyText = ref("");
const replySaving = ref(false);

/** 附件大小显示，学生主要关心「是不是大文件」。 */
function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

async function downloadInboxFile(att: MentorAttachment): Promise<void> {
  try {
    await apiDownloadMentorAttachment(att);
  } catch {
    ElMessage.error("下载失败");
  }
}

/** 学生交文件。成功后只替换这一条留言，避免整箱重载导致滚动位置丢失。 */
async function uploadInboxFile(
  feedbackId: string,
  uploadFile: { raw?: File }
): Promise<void> {
  const file = uploadFile.raw;
  if (!file) return;
  try {
    const updated = await apiUploadMentorAttachment(feedbackId, file);
    const target = inbox.value?.items.find((row) => row.id === feedbackId);
    if (target) target.attachments = updated.attachments;
    ElMessage.success(`已提交 ${file.name}`);
  } catch (error) {
    ElMessage.error(
      error instanceof ApiRequestError ? error.message : "上传失败"
    );
  }
}

function startReply(item: MentorFeedback): void {
  replyEditing.value = item.id;
  replyText.value = item.student_reply ?? "";
}

function cancelReply(): void {
  replyEditing.value = null;
  replyText.value = "";
}

/** 把后端返回的最新那条写回列表，避免整表重拉（会打断用户阅读位置）。 */
function applyReply(updated: MentorFeedback): void {
  const target = (inbox.value?.items ?? []).find((x) => x.id === updated.id);
  if (target) {
    target.student_reply = updated.student_reply;
    target.replied_at = updated.replied_at;
    target.status = updated.status;
    target.done_at = updated.done_at;
    target.read_at = updated.read_at;
  }
}

async function submitReply(item: MentorFeedback): Promise<void> {
  const text = replyText.value.trim();
  if (text === "") {
    ElMessage.warning("先写点内容再发；想撤回请点「撤回」");
    return;
  }
  replySaving.value = true;
  try {
    const updated = await apiReplyMentorFeedback(item.id, text);
    applyReply(updated);
    replyEditing.value = null;
    replyText.value = "";
    ElMessage.success("已回复导师");
  } catch {
    ElMessage.error("回复失败，请重试");
  } finally {
    replySaving.value = false;
  }
}

async function clearReply(item: MentorFeedback): Promise<void> {
  try {
    // 后端把空内容解释为「撤回」，同时清掉 replied_at，不留孤儿时间戳
    const updated = await apiReplyMentorFeedback(item.id, "");
    applyReply(updated);
    ElMessage.success("已撤回回复");
  } catch {
    ElMessage.error("撤回失败，请重试");
  }
}

async function markDone(item: MentorFeedback): Promise<void> {
  try {
    const updated = await apiUpdateMentorFeedback(item.id, { status: "done" });
    const target = (inbox.value?.items ?? []).find((x) => x.id === item.id);
    if (target) {
      target.status = updated.status;
      target.done_at = updated.done_at;
      target.read_at = updated.read_at;
    }
    if (inbox.value) {
      inbox.value = {
        ...inbox.value,
        pending: inbox.value.items.filter((x) => x.status === "pending").length,
        unread: inbox.value.items.filter((x) => !x.read_at).length,
      };
    }
    ElMessage.success("已标记为办完");
  } catch {
    ElMessage.error("标记失败，请重试");
  }
}

/* 全局搜索面板（C1）。Ctrl+K / Cmd+K 唤起。
   放在布局而不是某个页面：26 个页面都要能随时找一条记录，
   挂到页面里就成了"每个页面各挂一次"。 */
const searchOpen = ref(false);

// ---- 任务浮窗（B2-8） ----
const jobCenter = useJobCenter();

/** 「查看结果」：按 kind 跳到结果所在页。
 *  只处理已实现的 kind；其余给一个明确提示而不是跳到无关页面。 */
function onJobView(): void {
  const job = jobCenter.state.job;
  if (!job || !job.result_ref) {
    return;
  }
  if (job.kind === "review") {
    // 综述详情靠 URL query 打开，列表页会自己读取
    void router.push({ path: "/reviews", query: { review: job.result_ref } });
    jobCenter.dismiss();
    return;
  }
  if (job.kind === "achievement_script") {
    // 讲解稿（B5-25）：成果页读 query 打开对应版本。不这么做的话，
    // 生成完点「查看结果」只会落到成果看板，还得自己去翻历史版本。
    void router.push({ path: "/achievements", query: { script: job.result_ref } });
    jobCenter.dismiss();
    return;
  }
  if (job.kind === "paper_batch") {
    // 论文批量（B2-7）：产物写在章节正文上，result_ref 就是草稿 id
    void router.push({ path: "/papers", query: { draft: job.result_ref } });
    jobCenter.dismiss();
    return;
  }
  if (job.kind === "idea") {
    // 研究方案（B2-7）：result_ref 是 idea id，进页直接开详情抽屉
    void router.push({ path: "/ideas", query: { idea: job.result_ref } });
    jobCenter.dismiss();
    return;
  }
  if (job.kind === "brief") {
    // 简报（B2-7）：简报不慢，前端本来就走同步 —— 真走到这里说明有人用了
    // ?async=true。仍然给一个明确去向，而不是「入口还没接上」。
    void router.push({ path: "/briefs" });
    jobCenter.dismiss();
    return;
  }
  ElMessage.info("这类任务的结果入口还没接上，可在对应页面查看列表");
}

async function onJobCancel(): Promise<void> {
  try {
    await ElMessageBox.confirm(
      "取消后已完成的部分会丢弃，需要重新发起。确定取消吗？",
      "取消任务",
      { confirmButtonText: "取消任务", cancelButtonText: "继续等待", type: "warning" },
    );
  } catch {
    return; // 用户点了「继续等待」
  }
  await jobCenter.cancel();
}

/* 我的操作历史（C2）。撤销窗口只有 5 秒，超时之后"我刚才做了什么"无处可查。 */
const activityOpen = ref(false);

/* 每 2 分钟拉一次：导师那边写完不会主动通知，轮询是最省事的方案。
   后台标签页浏览器会自动降频，不会真的每 2 分钟发一次请求。 */
let inboxTimer: ReturnType<typeof setInterval> | null = null;

onMounted(() => {
  void loadInbox();
  inboxTimer = setInterval(() => void loadInbox(), 120_000);
  // 扩展工具的展开状态由下面 watch(extraStorageKey) 负责 —— 它跟着 auth.user.role 走，
  // 角色没拉到时读一次 guest 的 key，拉到后会再读一次。这里不再重复读。
  // 起步线的收起状态 + 首拉
  try {
    seedDismissed.value = window.localStorage.getItem(SEED_DISMISS_KEY) ?? "";
  } catch {
    seedDismissed.value = "";
  }
  void loadSeed(true);
  /* 首页「等你处理」里的「导师留言 N 条未读」点击后不跳页，而是打开这个抽屉。
     用 window 事件而不是 store：抽屉状态属于布局，
     为一个"打开抽屉"建全局 store 不划算；事件语义也更窄（不携带数据）。 */
  window.addEventListener("scia:open-inbox", handleOpenInboxEvent);
});

onMounted(() => {
  bindHotkeys();
});

onUnmounted(() => {
  if (inboxTimer !== null) clearInterval(inboxTimer);
  window.removeEventListener("scia:open-inbox", handleOpenInboxEvent);
  // 逐个摘掉自己注册的键：注册表是模块级的，不摘会留到下一个页面
  for (const off of offHotkeys) off();
  offHotkeys.length = 0;
});

/**
 * 全局快捷键（G2 之后统一走注册表）。
 *
 * ## 为什么从手写 if 改成注册表
 *
 * 这里原来是一条 if 长链：`Ctrl+K` 一个、`Ctrl+H` 一个、`Escape` 一个，
 * 每个都要自己判 `ctrlKey || metaKey`、自己判 `altKey`、自己决定
 * `preventDefault` 的时机。再加一个就要再抄一遍那三个判断。
 *
 * 交给 `useHotkeys` 之后，这三件事在一处定义，各页只声明「哪个键、做什么」。
 *
 * ## `Ctrl+K` 为什么允许在输入框里触发
 *
 * 命令面板的标准行为（VS Code / Slack / Linear）。写论文写到一半想查一条文献，
 * 不该先点空白处再按快捷键。`Ctrl+H` 与 `Escape` 不需要这个例外。
 *
 * ## `Escape` 的 preventDefault 必须留给 handler
 *
 * 抽屉没开时按 Esc 什么都不该发生 —— 包括**不该阻止冒泡**。
 * 注册表统一 preventDefault 的话，它会先吃掉这次按键，Element Plus 的
 * 对话框（Esc 关闭）在抽屉页面里就失效了。
 */
const offHotkeys: Array<() => void> = [];

function bindHotkeys(): void {
  offHotkeys.push(
    registerHotkey({
      combo: "Ctrl+K",
      owner: "DefaultLayout/搜索",
      allowInInput: true,
      handler: () => {
        searchOpen.value = true;
      },
    }),
    registerHotkey({
      combo: "Ctrl+H",
      owner: "DefaultLayout/操作历史",
      handler: () => {
        activityOpen.value = true;
      },
    }),
    registerHotkey({
      combo: "Escape",
      owner: "DefaultLayout/收起抽屉",
      allowInInput: true,
      preventDefault: false,
      handler: (ev) => {
        if (!navOpen.value) return;
        ev.preventDefault();
        closeNav();
        /* 收起后把焦点还给汉堡按钮，否则焦点留在已被移除的子树里
           （落到 body，Tab 从头开始）。 */
        void nextTick(() => {
          document.querySelector<HTMLElement>("[data-nav-toggle]")?.focus();
        });
      },
    }),
  );
}

/** 事件回调必须是稳定引用，否则 removeEventListener 摘不掉 */
function handleOpenInboxEvent(): void {
  void openInbox();
}

/* 统一线性图标：20px 视窗、1.5px 描边、round 端点，风格与全站一致。
   顺序即菜单顺序（学长给的 11 项 + 「科研绘图与图谱」+ 「科研配图」，共 13 项）。
   老页面 4 项（/briefs /reviews /feedback /domain）
   从菜单里移除但路由保留，直接敲 URL 仍可进入，见 router/index.ts 注释。 */
const MENU_ICONS: Record<string, string> = {
  "/": "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  // #1 科研选题：灯泡
  "/topics":
    "M9 18h6M10 21h4M12 3a6 6 0 0 1 4 10.5c-.7.6-1 1.5-1 2.5h-6c0-1-.3-1.9-1-2.5A6 6 0 0 1 12 3z",
  // #2 联网文献检索：放大镜 + 地球纬线暗示「联网」
  "/search": "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.35-4.35M3 11h16M11 3c2.5 2.5 2.5 13.5 0 16M11 3C8.5 5.5 8.5 16.5 11 19",
  // #3 文献库与 PDF：书 + PDF 角标
  "/library":
    "M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5zM4 17.5h16M8 7h8M8 10.5h5",
  // 知识库：检索框 + 命中片段（放大镜叠在卡片上）
  "/knowledge":
    "M4 5.5A1.5 1.5 0 0 1 5.5 4H18a1.5 1.5 0 0 1 1.5 1.5V15a1.5 1.5 0 0 1-1.5 1.5H8L4 20zM11 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM13.6 12.1l2.4 2.4",
  // 配图理解：相框 + 山形 + 一个点（2026-11-20 补：此前只有标签没有图标）
  "/vision": "M3 5.5h18v13H3zM3 15.5l4.5-4 3.5 3 3-2.5 6.5 5.5M16 9.5h.01",
  // 大模型对比：两个并排面板 + 中间对照线
  "/llm-compare": "M4 6h7v12H4zM13 6h7v12h-7zM11 12h2",
  // #4 文献辅助处理：翻开的书 + 文本行
  "/reader":
    "M12 6.5C10.5 5 8.5 4 6 4H3v14h3c2.5 0 4.5 1 6 2.5M12 6.5C13.5 5 15.5 4 18 4h3v14h-3c-2.5 0-4.5 1-6 2.5M12 6.5v14",
  // 文献笔记（F1）：便签 + 折角，与「精读」的翻书区分开 ——
  // 两者都在「读完留下什么」，用同一个图标会让人每次都要读文字
  "/notes":
    "M5 3h9l5 5v13H5zM14 3v5h5M9 12h6M9 16h4",
  // #5 科研 IDR：点子 + 星芒
  "/ideas":
    "M12 3l1.8 4.9L19 9.7l-5.2 1.8L12 16.4l-1.8-4.9L5 9.7l5.2-1.8zM18 16l.9 2.1L21 19l-2.1.9L18 22l-.9-2.1L15 19l2.1-.9z",
  // 科研绘图与图谱：三节点连线（一个主节点引出两个子节点，读起来就是「知识网络」）
  "/graph":
    "M12 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM5 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM19 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM12 9v3M12 12l-5.2 3.2M12 12l5.2 3.2",
  // #6 实验对比辅助：两组试管 / 对比柱
  "/experiments":
    "M4 20V10M4 10l2-2M4 10l-2-2M12 20V4M12 4l2 2M12 4l-2 2M20 20V14M20 14l2-2M20 14l-2-2M2 20h20",
  // 科研绘图（AC-04 + 示意图合并）：画框 + 三根柱子，与「知识图谱」的节点连线区分开
  "/figures": "M4 3h16v13H4zM8 13V9M12 13V7M16 13v-2M9 20h6",
  // #7 RAG 知识库问答：对话气泡
  "/qa":
    "M21 12a8 8 0 0 1-8 8H4l2.3-2.9A8 8 0 1 1 21 12zM9 10a3 3 0 0 1 5.5-1.6M12 14h.01",
  // #8 多智能体协作：中心节点 + 四方连接
  "/agents":
    "M12 2v3M12 19v3M2 12h3M19 12h3M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2",
  // #9 论文撰写与修改：纸 + 笔
  "/papers":
    "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h4M17 20l3-3-1.5-1.5-3 3z",
  // #10 投稿状态监测：发送 + 状态点
  "/submissions":
    "M21 3L3 10.5l7 3M21 3l-6 18-4.5-7.5M21 3L10 13.5",
  // #11 成果展示与 PPT：奖牌 + 投影幕
  "/achievements":
    "M4 4h16v10H4zM12 14v4M8 21h8M9 4l3 4 3-4M10 8h4",
  "/briefs":
    "M5 3h14a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM8 8h8M8 12h8M8 16h5",
  "/reviews":
    "M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9zM19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z",
  "/feedback":
    "M21 12a9 9 0 1 1-4.4-7.7L21 3l-1 4.4A8.96 8.96 0 0 1 21 12zM8 12h.01M12 12h.01M16 12h.01",
  "/domain":
    "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2c3 3.5 3 16.5 0 20M12 2c-3 3.5-3 16.5 0 20",
  "/admin/users":
    "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75",
  "/admin/audit-logs":
    "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M9 13h6M9 17h4",
  "/admin/mentor":
    "M12 3L2 8l10 5 10-5-10-5zM6 10.5V16c0 1.5 2.7 3 6 3s6-1.5 6-3v-5.5M22 8v6",
};

/* 菜单文案：统一成纯中文、去掉冗余后缀。
 *
 * 2026-11-16 改。原本文案长度不齐：「科研绘图与图谱」8 字是全栏最长，
 * 「文献库与 PDF」「科研 IDR」「RAG 知识库问答」中英混排 —— 对非本专业用户不友好。
 *
 * 2026-12-03 命名统一：`IDR` / `Idea` / 「研究方案」原先是同一个东西的三个名字
 * （菜单「Idea 工作台」/ 区块「生成 Idea」/ 按钮「生成 IDR」）。
 * **现在界面统一叫「研究方案」**，代码标识符（`IdeaView.vue` / `idea_id` / `/ideas`）不动。
 * 依据：`docs/工作计划表.md` D-03、`docs/术语表.md` §二。
 *
 * 旧注释「保留『科研 IDR』：这是学长原话里的名字，改了反而对不上」**已作废** ——
 * 汇报时口头仍可说 IDR，但界面不该让新用户猜。 */
const MENU_LABELS: Record<string, string> = {
  "/": "工作台",
  "/topics": "科研选题",
  "/search": "文献检索",
  "/library": "文献库",
  "/knowledge": "知识库",
  "/reader": "文献精读",
  // F1：笔记是「收集」阶段的产出（读完留下的东西），不进扩展组。
  // 扩展组放的是工具（问答 / 配图 / 多智能体），笔记不是工具。
  "/notes": "文献笔记",
  "/ideas": "研究方案",
  "/graph": "知识图谱",
  "/experiments": "实验对比",
  "/figures": "科研绘图",
  "/qa": "知识库问答",
  "/vision": "配图理解",
  "/llm-compare": "大模型对比",
  "/agents": "多智能体协作",
  "/papers": "论文撰写",
  "/submissions": "投稿监测",
  "/achievements": "成果展示",
  // 2026-12-06 综述放回「成稿」组（D-01）。
  // 菜单名用「检索与综述」而不是页面标题「RAG 检索与综述」：菜单栏窄，
  // 且 `RAG` 是对非本专业用户不友好的缩写（同 2026-11-16 去英文前缀的口径）。
  // 页面 h1 仍由 route.meta.title 给全名，两者不一致是可接受的
  // —— `/agents` 也是这样（菜单「多智能体协作」/ 标题「多智能体」）。
  "/reviews": "检索与综述",
  // 老页面：保留图标与名称，仅从菜单渲染序列里排除（MENU_STAGES / EXTRA_MENU_ORDER 都不含它们）
  "/briefs": "文献简报",
  "/feedback": "反馈与迭代",
  "/domain": "领域知识",
  "/admin/users": "会员审核",
  "/admin/audit-logs": "审计日志",
  "/admin/mentor": "导师工作台",
};

/* 菜单顺序的沿革（保留记录，避免重复踩同样的坑）：
 *
 *   - 2026-11-13 学长给的主流程：检索 → 选题 → 文献处理 → IDR → 实验 → 论文 → 投稿 → 成果
 *   - 2026-11-15 修：原来「选题」在「检索」前，但页面里的 FlowNext 是从检索指向选题，
 *     顺序自相矛盾 —— 顺着菜单点第一站是选题，而选题页需要先有文献参考。
 *   - 2026-12-02（v2）：12 项平铺改为 4 阶段分组，见 MENU_STAGES。
 *     顺序本身不变，只是加了层级。
 *
 * 为什么用数组而非从 MENU_ICONS 过滤：对象 key 顺序在 JS 里虽然稳定，
 * 但依赖它排版式是有隐患的（有人调整 icon 定义顺序，菜单顺序就跟着乱）。
 */

/* 科研阶段分组（v2 新增，2026-12-02）
 *
 * ## 为什么加
 * 原来 12 项平铺，读不出「我在第几步」。菜单只表达「有这 12 个功能」，
 * 不表达研究流程。分组之后「现在做到哪」变成一眼可见。
 *
 * ## 组的顺序与内容
 * 工作台不属于任何阶段（它是入口，不是流程的一步），单独置顶。
 * 收集 → 构思 → 验证 → 成稿，对应研究的四个真实阶段。
 *
 * ## 综述为什么在成稿组的第一个（2026-12-06）
 * 综述是成稿段的**第一份产出**：先把别人的工作梳理成文，才谈得上写自己的论文。
 * 原先它挂在成果页上（语义错位：综述是「过程材料」不是「成果」），
 * 后来从菜单里摘掉只留路由 —— 结果就是**功能齐全但没人能找到**，
 * 正是这个仓库最典型的「做了但接不上」。依据 D-01。
 *
 * ## 加项时必须只在**一处**加
 * `/figures` 曾在「验证」组和扩展组各写一次，渲染不去重 → 侧栏出现两个「科研绘图」，
 * 26 页验收只测主区域、不测侧栏，所以两边都没报错。
 * `tests/menu-structure.spec.ts` 现在会静态扫这个数组，重复即失败。
 */
const MENU_STAGES: { label: string; paths: string[] }[] = [
  { label: "收集", paths: ["/search", "/library", "/reader", "/notes", "/knowledge"] },
  { label: "构思", paths: ["/topics", "/ideas", "/graph"] },
  { label: "验证", paths: ["/experiments", "/figures"] },
  { label: "成稿", paths: ["/reviews", "/papers", "/submissions", "/achievements"] },
];

/* 工作台单独一项，渲染在分组之前 */
const HOME_PATH = "/";

/* 扩展工具：不在主流程上的增强能力，**默认收起**。
 *
 * ## 为什么要收
 *
 * 2026-11-16 实测：17 项菜单 × 40px = 680px，加顶部 118 + 底部 84 = 882px。
 * （这里的 40 只是项高，没算相邻 margin。真实行距 44，17 项 = 748px；
 *  下面 11-24 的实测已按 44 口径重算，两处不要混着看。）
 * 1440×900 恰好不滚，但 **1280×800 滚 82px、1440×768 滚 114px** ——
 * 最后一项「多智能体协作」完全看不到，也没有任何「还有更多」的提示。
 * 学长原话：「不要有太多滚动的菜单」。
 *
 * 收成 5 项后（11-17 「科研示意图」并入「科研绘图」后从 6 变 5；
 * 12-02 「科研绘图」归入「验证」阶段组，扩展组剩 4 项）：
 * 11 项 × 44 + 折叠行 31 = 515px，加其余约 202px = 717px，
 * 1280×800 下余量约 83px。
 *
 * **行距是 44 不是 40**：`.el-menu-item` 有 `margin: 4px 0`，相邻 li 的垂直 margin
 * 会折叠成 4px，所以行距 = 高 40 + 4。这一版之前一直按 40 算，
 * 12 行就少算 48px —— 是「折叠后应该刚好不滚」这个判断连错几次的根源。
 * 2026-11-24 探针实测：1440×900 行距 44，1280×800 走紧凑模式 38。
 *
 * ## 为什么折叠而不是删掉
 *
 * RAG 问答与多智能体学长说过「先往后放」，但那是**优先级**不是**移除**。
 * 折叠能让用户发现它们，删掉就找不到了。 */
const EXTRA_MENU_ORDER: string[] = [
  // 2026-12-02 修正：`/figures` 原来同时出现在这里与 MENU_STAGES 的「验证」组，
  // 渲染不去重 → 侧栏出现两项「科研绘图」（实测 18 项里有 1 组重复）。
  // 科研绘图属于研究流程的验证阶段（画实验结果图），留在阶段组里，从扩展组移除。
  "/qa",
  "/vision",
  "/agents",
  // `/llm-compare` 于 2026-12-08 从扩展组**移出**（B6-8），改挂用户菜单的下拉里。
  //
  // 理由：它是**开发者工具**，不是研究生工具 —— 页面回答的是
  // 「花多少 token、等多久、算不算钱」，那是维护者评估成本时才看的。
  // 研究生每天开侧栏都要扫过它一次，而一年可能点不到两次。
  //
  // 为什么不干脆删掉页面：甲方（学长）明确提过要它（「两个对比一下，
  // 因为本地的没有 token 消耗，不花钱」）。折叠不够，移出侧栏才不占视觉权重，
  // 但入口必须还在 —— 放在用户菜单里，谁需要谁找得到。
];

/* ---------------- 扩展工具折叠 ----------------
 *
 * 展开状态存 localStorage，**按角色分键**。
 *
 * ## 为什么必须分键
 *
 * 原来三端共用一个 key（`scia_menu_extra_open`）。学生端点开一次「扩展工具」，
 * 同一浏览器换管理员账号 → 首帧就是展开态 → 管理端 14 行 + 展开的扩展项，
 * 侧栏溢出 197px。localStorage 是永久的，点一次此后每次都坏。
 *
 * ## 为什么不做旧值迁移
 *
 * 旧 key 存的 `"1"` 意思是「上次那个角色点开过」，不是「当前角色想展开」。
 * 迁移过来等于把所有老用户一次性打回溢出态。新 key 没设置就是 false，这才是对的。
 */
const EXTRA_OPEN_KEY_PREFIX = "scia_extra_menu_open:";

const extraOpen = ref<boolean>(false);

/** 分键后缀用 UserRole 本身，未登录时给 guest —— 换角色即换 key，互不影响 */
const extraStorageKey = computed<string>(
  () => `${EXTRA_OPEN_KEY_PREFIX}${auth.user?.role ?? "guest"}`,
);

/** 角色确定（含换账号）时重读该角色自己的展开状态。
 *  不能在 onMounted 里读一次就完 —— auth.user 是异步拉的，挂载那一刻还是 null。 */
watch(
  extraStorageKey,
  (key) => {
    try {
      extraOpen.value = window.localStorage.getItem(key) === "1";
    } catch {
      extraOpen.value = false;
    }
  },
  { immediate: true },
);

/** 当前路由是否落在扩展组里 —— 只用来在折叠行上标「你在这儿」，不再触发展开 */
const routeInExtra = computed<boolean>(() => EXTRA_MENU_ORDER.includes(route.path));

/** 折叠行上显示的当前页名。只在落在扩展组里时有值 */
const currentExtraLabel = computed<string>(
  () => (routeInExtra.value ? (MENU_LABELS[route.path] ?? "") : ""),
);

/** 折叠组是否实际展开：**只由用户的选择决定**。
 *
 *  11-24 前这里是 `extraOpen.value || routeInExtra.value` —— 进 /llm-compare
 *  或 /agents 会强制展开，而这两个页面正是要给人看的，等于每次演示都踩 197px
 *  滚动。位置感改由折叠行的 data-current（2px 印章红竖标）承担，不再靠展开。 */
const extraExpanded = computed<boolean>(() => extraOpen.value);

function toggleExtra(): void {
  extraOpen.value = !extraOpen.value;
  try {
    window.localStorage.setItem(extraStorageKey.value, extraOpen.value ? "1" : "0");
  } catch {
    // 隐私模式 / 存储满：不记住也无所谓，本次会话内仍可用
  }
}

/* 组内项数，显示在折叠行右侧 —— 让用户知道里面有东西 */
const extraCount = computed<number>(() => EXTRA_MENU_ORDER.length);

/* 管理端菜单：与业务菜单分开渲染。
   可见性按路径的角色映射判断——「导师工作台」导师也要能看到（mentor + admin），
   审核与审计仍只有 admin。前端隐藏只是减少误点，后端有 RBAC 强制校验。 */
const ADMIN_MENU_ORDER: string[] = ["/admin/users", "/admin/mentor", "/admin/audit-logs"];

const ADMIN_MENU_ROLES: Record<string, string[]> = {
  "/admin/users": ["admin"],
  "/admin/mentor": ["admin", "mentor"],
  "/admin/audit-logs": ["admin"],
};

function canSeeAdminMenu(path: string): boolean {
  const roles = ADMIN_MENU_ROLES[path];
  return Boolean(roles && auth.user && roles.includes(auth.user.role));
}

/* ---- 三端识别（UI-04 / P2-㉓ 2026-11-26 收敛）----
   学长要求「三个角色端做出差异」。差异只保留**一处**表达，纯前端呈现，不涉及权限：

     侧栏 logo 下方一行 = 6px 色点 + 端名文字（如「● 学生端」）

   为什么只留这一处：
   - 角色文字必须常驻且只有一处。`≤768` 时顶栏 `.layout__user-name` 被 display:none
     静默隐藏，所以「只留顶栏」在手机上等于 0 处；侧栏抽屉那时候还在，留这里才保底。
   - 色点不能单独承担身份：蓝 #2563eb 与紫 #7c3aed 在红绿色盲模拟下几乎同色，
     6px 圆点上差异为 0 —— 文字负责「是哪个端」，色点只负责「不必读字就更快」。
   - 删掉的三处（内容区顶部 3px 全宽彩条 + 右上胶囊、侧栏顶部 2px 彩线、顶栏
     「姓名（会员）」括号）都是同一份信息的重复：前两者不参与文档流的绝对定位元素，
     删掉不需要任何 padding 补偿；顶栏括号则是第 3 次出现，且用的是账号属性词汇
     （`ROLE_LABELS` 的「会员」）而不是工作区词汇（「学生端」）。

   真权限仍由后端 RBAC 强制；这里只解决「一眼看出自己在哪个端」。
   管理端用中性 slate 而非琥珀：管理端主战场（账号审核页）本身就是全站琥珀最密集
   的页面，身份灯在那里只会被读成「报警」；且琥珀从此专做「需核实/待审核」语义色。 */
type WorkspaceTone = "blue" | "purple" | "slate";

/**
 * 三端密度档位。挂在 `.layout` 根元素上，由 main.css 的
 * `[data-density="..."]` 接管，只改三个变量（卡片内边距 / 表格行高 / 区块间距）。
 *
 * 为什么放在这里而不是各页面自己写：同一个页面（比如文献库）三端都要用，
 * 如果每页各写一套，三端会出现 11 × 3 份分支。挂在layout 上，
 * 一处声明、全站继承。
 */
type DensityTone = "guide" | "overview" | "audit";

interface Workspace {
  label: string;
  hint: string;
  tone: WorkspaceTone;
  /** 信息密度档位：学生端最松、管理端最紧 */
  density: DensityTone;
}

const WORKSPACES: Record<string, Workspace> = {
  member: { label: "学生端", hint: "科研全流程", tone: "blue", density: "guide" },
  mentor: { label: "导师端", hint: "指导与查看学生进展", tone: "purple", density: "overview" },
  admin: { label: "管理端", hint: "账号审核与系统审计", tone: "slate", density: "audit" },
  // 访客只读浏览，用学生端档位 —— 他看到的内容和学生一样，密度不该突然变紧
  guest: { label: "访客端", hint: "只读浏览", tone: "blue", density: "guide" },
};

const workspace = computed<Workspace>(() => {
  const role = auth.user?.role ?? "guest";
  return WORKSPACES[role] ?? WORKSPACES.guest;
});

/* 管理端菜单是否要显示分组标题：一个能看的都没有就不显示 */
const hasAdminSection = computed<boolean>(() =>
  ADMIN_MENU_ORDER.some((path) => canSeeAdminMenu(path)),
);

</script>

<template>
  <!-- data-density：三端密度档位，纯 CSS 变量分发，不影响权限与路由 -->
  <el-container class="layout" :data-density="workspace.density">
    <!-- 键盘用户跳过侧栏直接到正文：不做这个，Tab 要走完全部导航项才能进入内容 -->
    <a href="#main-content" class="skip-to-content">跳到主内容</a>
    <el-aside
      width="216px"
      class="layout__aside"
      :class="{ 'is-open': navOpen }"
      :data-tone="workspace.tone"
    >
      <div class="layout__logo">
        <!-- 品牌 Logo：几何线性四角星 + 星芒（源自 public/logo-mark.svg，内联以便跟随主色变量） -->
        <svg class="layout__logo-icon" viewBox="0 0 32 32" aria-hidden="true">
          <path
            d="M13.5 3.4l2.9 7.2 7.2 2.9-7.2 2.9-2.9 7.2-2.9-7.2L3.4 13.5l7.2-2.9z"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linejoin="round"
            stroke-linecap="round"
          />
          <path
            d="M25.2 20.2l1.5 3.6 3.6 1.5-3.6 1.5-1.5 3.6-1.5-3.6-3.6-1.5 3.6-1.5z"
            fill="currentColor"
            stroke="none"
          />
        </svg>
        <span>科研辅助 Agent</span>
      </div>

      <!-- 角色行：6px 色点 + 端名。全站唯一的角色文字表达（P2-㉓）。
           title 挂在整行而不是 6px 点上 —— 6px 是极小的命中目标，鼠标找不到它。
           不铺底色、不加圆角、不做 hover 反馈：这一行不可点，给了反馈反而像控件。 -->
      <div class="layout__workspace" :title="`${workspace.label} · ${workspace.hint}`">
        <span class="layout__workspace-dot" aria-hidden="true"></span>
        <span class="layout__workspace-label">{{ workspace.label }}</span>
      </div>

      <el-menu
        :default-active="activeMenu"
        router
        class="layout__menu"
        aria-label="主导航"
      >
        <!-- 工作台：不属于任何阶段，单独置顶（v2，2026-12-02） -->
        <el-menu-item
          :index="HOME_PATH"
          :aria-current="activeMenu === HOME_PATH ? 'page' : undefined"
        >
          <svg class="layout__menu-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path :d="MENU_ICONS[HOME_PATH]" />
          </svg>
          <span>{{ MENU_LABELS[HOME_PATH] }}</span>
        </el-menu-item>

        <!-- 4 个科研阶段：收集 / 构思 / 验证 / 成稿
             分组标签用 li + role=presentation —— 它不承载交互，
             放进 menubar 会触发 axe 的 aria-required-children。
             MENU_STAGES 是唯一的菜单顺序来源（旧 MENU_ORDER 已并入它）。 -->
        <template v-for="stage in MENU_STAGES" :key="stage.label">
          <li class="v2-stage" role="presentation">{{ stage.label }}</li>
          <el-menu-item
            v-for="path in stage.paths"
            :key="path"
            :index="path"
            :aria-current="activeMenu === path ? 'page' : undefined"
          >
            <svg class="layout__menu-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path :d="MENU_ICONS[path]" />
            </svg>
            <span>{{ MENU_LABELS[path] }}</span>
          </el-menu-item>
        </template>

        <!-- 扩展工具：默认收起。折叠行本身不是路由项，所以用 li + button
             而不是 el-menu-item —— 后者会参与 default-active 匹配，
             点它会被当成"跳转失败"。 -->
        <!-- role=menubar 只允许 menuitem 类子角色。原来这里是 role=button，
             axe 判 aria-required-children（critical）；而 role=none 包 button
             同样不行（none 把那层从无障碍树里摘掉，button 又成了 menubar 的直接子节点）。
             改成 menuitem：语义上它本来就是一个「展开子菜单」的菜单项，
             aria-expanded 挂在 menuitem 上也是合规写法（ARIA 1.2）。 -->
        <!-- aria-label 必须以**可见文本**开头（P3-⑲ 2026-11-26）。
             可见文本是「扩展工具 · 知识库问答 5」，原来写成
             「扩展工具，5 项，已折叠，当前页面：知识库问答」——
             逗号隔断 + 词序不同，可见文本不是它的子串，axe 判 serious：
             label-content-name-mismatch（语音控制念「知识库问答」时对不上名字）。
             现在按「可见文本 + 状态」拼接，既保留状态信息又满足子串要求。 -->
        <li
          class="layout__menu-group layout__menu-group--toggle"
          role="menuitem"
          tabindex="0"
          :data-current="routeInExtra && !extraExpanded ? 'true' : undefined"
          :aria-expanded="extraExpanded"
          :aria-current="routeInExtra && !extraExpanded ? 'page' : undefined"
          :aria-label="`扩展工具 ${extraCount} 项，${extraExpanded ? '已展开' : '已折叠'}`"
          :title="
            extraExpanded
              ? '收起扩展工具'
              : routeInExtra
                ? `展开扩展工具（当前：${currentExtraLabel}）`
                : '展开扩展工具'
          "
          @click="toggleExtra"
          @keydown.enter.prevent="toggleExtra"
          @keydown.space.prevent="toggleExtra"
        >
          <!-- ## aria-label 为什么不再拼「· 当前页名」（2026-12-08）
               可见内容是「扩展工具」+ 数量徽标 `3`，拼起来是「扩展工具 3」。
               原来 aria-label 写成「扩展工具 · 知识库问答 3，已折叠」——
               `· 知识库问答` 插在中间，导致**无障碍名称不连续包含可见文本**，
               axe 会判 WCAG 2.5.3（label-content-name-mismatch）。
               语音控制用户说「点击扩展工具 3」时匹配不到。

               「当前在哪一项」改由 `aria-current="page"` 承担（本元素已有），
               读屏用户靠它定位，不靠标签里的一句话。 -->
          <span>扩展工具</span>
          <!-- v2：去掉「· 当前页名」后缀。
               原来它在折叠行上写「· 知识库问答」，但侧栏只有 196px，
               这项可用宽度约 85px，后缀被压成「· 知…」—— 三个字里只出一个，
               既不能定位也不能识别，纯粹是残字噪音。
               位置感改由两处承担：
                 ① 折叠行本身带 2px 印章红竖标（data-current 时）
                 ② 展开后当前项高亮
               这比一个截断的后缀更准确，也不占宽度。 -->
          <span class="layout__menu-group-count">{{ extraCount }}</span>
          <svg
            class="layout__menu-group-arrow"
            :class="{ 'layout__menu-group-arrow--open': extraExpanded }"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <path d="M9 6l6 6-6 6" />
          </svg>
        </li>
        <el-menu-item
          v-for="path in EXTRA_MENU_ORDER"
          v-show="extraExpanded"
          :key="path"
          :index="path"
          data-extra="true"
          :aria-current="activeMenu === path ? 'page' : undefined"
        >
          <svg class="layout__menu-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path :d="MENU_ICONS[path]" />
          </svg>
          <span>{{ MENU_LABELS[path] }}</span>
        </el-menu-item>

        <!-- 管理端项单独成组：与学生端的业务菜单视觉分离。
             分组标题按**角色**判断（admin 看「系统管理」，mentor 看「指导与监管」），
             原来写的是 `workspace.tone === "amber"` —— 身份色是装饰变量，
             拿它当业务判据，一改配色就会静默改掉一整个菜单分组的名字。 -->
        <template v-if="hasAdminSection">
          <li class="layout__menu-group" role="presentation">
            <span>{{ auth.user?.role === "admin" ? "系统管理" : "指导与监管" }}</span>
          </li>
          <el-menu-item
            v-for="path in ADMIN_MENU_ORDER"
            v-show="canSeeAdminMenu(path)"
            :key="path"
            :index="path"
            :aria-current="activeMenu === path ? 'page' : undefined"
          >
            <svg class="layout__menu-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path :d="MENU_ICONS[path]" />
            </svg>
            <span>{{ MENU_LABELS[path] }}</span>
          </el-menu-item>
        </template>
      </el-menu>
    </el-aside>

    <!-- 窄屏抽屉的遮罩：只在抽屉打开时存在，点一下收起 -->
    <div v-if="navOpen" class="layout__scrim" @click="closeNav"></div>

    <el-container>
      <el-header class="layout__header">
        <!-- 汉堡和面包屑包一层：顶栏是 space-between 两端对齐，
             多一个直接子元素会把面包屑挤到中间 -->
        <div class="layout__header-left">
          <button
            type="button"
            class="layout__burger"
            data-nav-toggle
            :aria-expanded="navOpen"
            aria-label="打开导航菜单"
            @click="navOpen = true"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
              <path d="M4 7h16M4 12h16M4 17h16" />
            </svg>
          </button>
          <nav class="layout__crumbs" aria-label="面包屑">
            <template v-for="(crumb, index) in breadcrumbs" :key="crumb.path + index">
              <span v-if="index > 0" class="layout__crumb-sep">/</span>
              <span v-if="crumb.last" class="layout__crumb layout__crumb--current">
                {{ crumb.title }}
              </span>
              <router-link v-else :to="crumb.path" class="layout__crumb">
                {{ crumb.title }}
              </router-link>
            </template>
            <!-- 窄屏只读标记：手机上操作表格容易误触，明确告诉用户场景 -->
            <span
              v-if="isNarrow"
              class="layout__ro"
              title="手机上为只读视图：可以查看内容，录入与生成请回电脑端"
            >
              只读
            </span>
          </nav>

          <!-- 起步线：新账号的下一步，随真实内容变化（详见脚本区注释）。
               只在宽度够时出现 —— 窄屏下面包屑先保，这条提示可以让位。 -->
          <div v-if="showSeed" class="layout__seed" role="group" aria-label="起步提示">
            <button
              type="button"
              class="layout__seed-main"
              :title="seedStage?.why"
              @click="goSeed"
            >
              <span class="layout__seed-step">第 {{ seedStage?.step }} 步</span>
              <span class="layout__seed-text">{{ seedStage?.text }}</span>
              <span class="layout__seed-arrow" aria-hidden="true">→</span>
            </button>
            <button
              type="button"
              class="layout__seed-close"
              aria-label="收起起步提示"
              title="收起（下次进入新阶段会再提示一次）"
              @click="dismissSeed"
            >
              ×
            </button>
          </div>
        </div>
        <div class="layout__user">
          <!-- 当前课题切换器（B2-11）。放在这里而不是各页里：课题是跨页面上下文，
               在文献库页里切、到综述页就改不了 —— 得跳回去改完再跳回来。
               它管 5 个模块的列表过滤（综述/论文/实验/成果/投稿）。 -->
          <ProjectSwitcher />

          <!-- 全局搜索入口（C1）。除了 Ctrl+K，也必须有个能点的东西 ——
               只给快捷键等于把功能藏起来：不知道快捷键的人永远发现不了，
               而移动端连键盘都没有。 -->
          <button
            type="button"
            class="layout__search-trigger"
            title="搜索标题（Ctrl+K）"
            aria-label="打开全局搜索"
            @click="searchOpen = true"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
              <circle cx="11" cy="11" r="7" />
              <path d="M21 21l-4.35-4.35" />
            </svg>
            <span class="layout__search-hint">搜索</span>
            <kbd class="layout__search-kbd">Ctrl K</kbd>
          </button>

          <!-- 操作历史入口（C2）。与搜索同理：只给快捷键等于把功能藏起来。 -->
          <button
            type="button"
            class="layout__bell"
            title="我的操作历史（Ctrl+H）"
            @click="activityOpen = true"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 7v5l3.5 2" />
            </svg>
            <span class="sr-only">我的操作历史</span>
          </button>

          <!-- 导师留言入口：有未读/未办才显示角标 -->
          <el-badge
            :value="inboxBadge"
            :hidden="inboxBadge === 0"
            :max="9"
            class="layout__badge"
          >
            <button
              type="button"
              class="layout__bell"
              :title="inboxBadge > 0 ? `导师留言 ${inboxBadge} 条待处理` : '导师留言'"
              @click="openInbox"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
                <path d="M13.7 21a2 2 0 0 1-3.4 0" />
              </svg>
              <span class="sr-only">导师留言</span>
            </button>
          </el-badge>
          <!-- 头像改成下拉：原来首页底部有一条 info-bar 显示姓名/角色/邮箱/上次登录，
               占了 ~36px 首屏高度。这些信息只在"我要确认自己是谁"时才看，
               放进下拉比常驻更合理，而且三端共用（首页不用再各写一份）。
               原来的「退出登录」文字按钮也收进这里，顶栏少一个按钮。 -->
          <el-dropdown trigger="click" placement="bottom-end" @command="onUserCommand">
            <span class="layout__user-trigger" role="button" tabindex="0">
              <span class="layout__avatar" aria-hidden="true">{{ avatarText }}</span>
              <span v-if="user" class="layout__user-name">
                {{ user.full_name }}
              </span>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <div v-if="user" class="layout__user-panel">
                  <p class="layout__user-row">
                    <span class="layout__user-key">姓名</span>{{ user.full_name }}
                  </p>
                  <p class="layout__user-row">
                    <span class="layout__user-key">角色</span>{{ ROLE_LABELS[user.role] }}
                  </p>
                  <p class="layout__user-row">
                    <span class="layout__user-key">邮箱</span>{{ user.email }}
                  </p>
                  <p class="layout__user-row">
                    <span class="layout__user-key">上次登录</span>{{ lastLoginText }}
                  </p>
                  <p class="layout__user-row">
                    <span class="layout__user-key">状态</span>{{ STATUS_LABELS[user.status] }}
                  </p>
                </div>
                <!-- 「工具与后台」入口（B6-11 + B6-8，2026-12-08）。
                     ## 为什么放这里而不是侧栏
                     这四项（会员审核 / 导师工作台 / 审计日志 / 大模型对比）
                     都不是「科研流程的一步」：前三个是管理动作，
                     最后一个是开发者工具。放进侧栏的阶段组会打乱
                     「收集→构思→验证→成稿」这条主线，放进扩展组也还是占位置。

                     ## 为什么不限角色
                     会员审核与审计日志只有管理员点得进去（进去会 403 或空列表），
                     但**入口本身不隐藏**。理由：用户知道「有这个东西、我没权限」
                     比「根本不知道有」好 —— 后者会让他以为系统缺功能。
                     导师工作台对导师与管理员可见。
                     大模型对比对所有角色开放（它是只读的对比工具）。

                     ## D-13 已定：用户菜单下拉，不是侧栏 -->
                <el-dropdown-item divided command="go:/admin/users">
                  会员审核
                </el-dropdown-item>
                <el-dropdown-item command="go:/admin/mentor">导师工作台</el-dropdown-item>
                <el-dropdown-item command="go:/admin/audit-logs">审计日志</el-dropdown-item>
                <el-dropdown-item command="go:/llm-compare">大模型对比</el-dropdown-item>
                <el-dropdown-item divided command="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>
      <el-main id="main-content" class="layout__main" tabindex="-1">
        <!-- 兜底页头已于 2026-12-04 删除（B2-3）。
             它存在的理由是「13 个页面自己没有页头」，现在 26 页全部显式用
             PageShell 渲染页头，兜底机制不再有用户 —— 而它本身带一个
             MutationObserver + 运行时 DOM 自查，是白付的复杂度：
             ① 用 canvas 档的页面（精读）不被它的四个选择器识别，会**双页头**；
             ② ForbiddenView 的 el-result 自带标题，兜底再补一个就是两个标题。
             删掉之后，「这页有没有页头」由模板决定，不再由运行时猜测。 -->
        <router-view v-slot="{ Component }">
          <Transition name="page-fade" mode="out-in">
            <component :is="Component" />
          </Transition>
        </router-view>
      </el-main>
    </el-container>

    <!-- 任务浮窗（B2-8）：挂在 layout 里，所以**任何页面**发起的长任务都能显示。
         不挂在具体页面里，是因为用户会在任务跑着的时候切页 —— 页面组件卸载后
         浮窗就没了，而任务还在跑，用户就失去了唯一能看到进度的地方。
         position:fixed，不受 .layout 的 overflow 影响。 -->
    <JobFloat
      v-if="jobCenter.state.job"
      :job="jobCenter.state.job"
      :cancelling="jobCenter.state.cancelling"
      @view="onJobView"
      @close="jobCenter.dismiss()"
      @cancel="onJobCancel"
    />

    <!-- 全局搜索面板（C1）。组件自己 teleport 到 body，所以挂在这里不会受
         .layout 的 overflow 影响。 -->
    <GlobalSearchPalette v-model="searchOpen" />
    <ActivityDrawer v-model="activityOpen" />

    <!-- 导师留言抽屉：导师写、学生读并可以回话。
         学长 11.13 要求「导师和学生之间还要做这个沟通」——只有「标记已办」
         是单向通知，学生要能把自己的情况问回去。 -->
    <!-- size 用 min()：固定 420px 在 390 宽的手机上会左边溢出 30px -->
    <el-drawer v-model="inboxOpen" title="导师留言" size="min(460px, 94vw)">
      <div v-loading="inboxLoading" class="inbox">
        <p v-if="inbox && inbox.total === 0" class="inbox__empty">
          还没有导师留言。导师在「导师工作台」给你的进展留言后，会出现在这里。
        </p>
        <ul v-else-if="inbox" class="inbox__list">
          <li
            v-for="item in inbox.items"
            :key="item.id"
            class="inbox__item"
            :class="{ 'inbox__item--done': item.status === 'done' }"
          >
            <div class="inbox__meta">
              <el-tag size="small" :type="item.kind === 'task' ? 'warning' : 'info'">
                {{ item.kind === "task" ? "待办" : "指导意见" }}
              </el-tag>
              <span class="inbox__mentor">{{ item.mentor_name }}</span>
              <span class="inbox__time">{{ formatDateTime(item.created_at) }}</span>
            </div>
            <p class="inbox__content">{{ item.content }}</p>

            <!-- 附件：导师给的资料 + 我交的作业。
                 11.15 会议明确要求「能传文件」，原来只能文字，
                 作业还得靠微信外发。 -->
            <div v-if="item.attachments.length > 0" class="inbox__files">
              <div v-for="att in item.attachments" :key="att.id" class="inbox__file">
                <el-tag size="small" :type="att.side === 'mentor' ? 'primary' : 'success'">
                  {{ att.side === "mentor" ? "导师资料" : "我的提交" }}
                </el-tag>
                <button type="button" class="inbox__file-name" @click="downloadInboxFile(att)">
                  {{ att.file_name }}
                </button>
                <span class="inbox__time">{{ formatFileSize(att.file_size) }}</span>
              </div>
            </div>
            <div class="inbox__upload">
              <el-upload
                :auto-upload="false"
                :show-file-list="false"
                :on-change="(f) => uploadInboxFile(item.id, f)"
              >
                <el-button size="small" text type="primary">+ 交文件</el-button>
              </el-upload>
            </div>

            <!-- 已回复：把说过的话显示出来，可改可撤 -->
            <div v-if="item.student_reply && replyEditing !== item.id" class="inbox__reply">
              <div class="inbox__reply-head">
                <span class="inbox__reply-label">我的回复</span>
                <span class="inbox__time">
                  {{ item.replied_at ? formatDateTime(item.replied_at) : "" }}
                </span>
              </div>
              <p class="inbox__reply-text">{{ item.student_reply }}</p>
              <div class="inbox__reply-actions">
                <el-button link type="primary" size="small" @click="startReply(item)">
                  修改
                </el-button>
                <el-button link type="danger" size="small" @click="clearReply(item)">
                  撤回
                </el-button>
              </div>
            </div>

            <!-- 回复输入：未回复时默认收起，点「回复导师」展开 -->
            <div v-else-if="replyEditing === item.id" class="inbox__reply-form">
              <el-input
                v-model="replyText"
                type="textarea"
                :rows="3"
                maxlength="2000"
                show-word-limit
                resize="none"
                placeholder="说明进展、提出问题、或说我需要什么支持"
              />
              <div class="inbox__reply-form-actions">
                <el-button size="small" @click="cancelReply">取消</el-button>
                <el-button
                  size="small"
                  type="primary"
                  :loading="replySaving"
                  @click="submitReply(item)"
                >
                  发送
                </el-button>
              </div>
            </div>

            <div class="inbox__foot">
              <el-tag v-if="item.status === 'done'" size="small" type="success">已办</el-tag>
              <el-button v-else link type="primary" size="small" @click="markDone(item)">
                标记已办
              </el-button>
              <el-button
                v-if="!item.student_reply && replyEditing !== item.id"
                link
                type="primary"
                size="small"
                @click="startReply(item)"
              >
                回复导师
              </el-button>
            </div>
          </li>
        </ul>
      </div>
    </el-drawer>
  </el-container>
</template>

<style scoped>
.layout {
  height: 100vh;
}

/* ---- 侧边导航：纯白底 + 右侧 1px 分割线（与顶栏同层，整体更干净） ---- */
.layout__aside {
  background: var(--scia-surface);
  border-right: 1px solid var(--scia-border, var(--scia-border));
  color: var(--scia-text-body, var(--scia-text-body));
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}

/* ---- Logo 区：线性图标 + 16px/600，上下内边距 24px ---- */
.layout__logo {
  padding: 24px 16px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-size: 17px;
  font-weight: 600;
  letter-spacing: 0.5px;
  color: var(--scia-text-title, var(--scia-text-title));
}

.layout__logo-icon {
  width: 22px;
  height: 22px;
  color: var(--scia-primary, var(--scia-primary));
  flex-shrink: 0;
}

/* ---- 三端识别（UI-04 / P2-㉓ 收敛后）----
   每条 .layout__aside[data-tone] 只覆盖 --ws-fg，唯一使用者是下方 6px 色点。
   用 data 属性而不是给每个角色写一套 class，是为了以后加角色只改 WORKSPACES 表。 */
.layout__aside[data-tone="blue"] {
  --ws-fg: var(--scia-primary);
}
.layout__aside[data-tone="purple"] {
  --ws-fg: var(--scia-tone-purple-fg);
}
.layout__aside[data-tone="slate"] {
  --ws-fg: var(--scia-text-body);
}

/* 角色行：身份灯 + 端名。不铺底色、不加圆角 —— 没有底和边就不需要圆角档位判断。
   左边缘 x = 24px（margin 12 + padding 12），与 .el-menu-item 的文字左对齐：
   侧栏已有居中 logo、左对齐菜单，这一行跟菜单走，读起来是「这段导航属于哪个工作区」。 */
.layout__workspace {
  margin: 0 var(--scia-space-3) var(--scia-space-2);
  padding: 0 var(--scia-space-3);
  height: 24px;
  display: flex;
  align-items: center;
  gap: var(--scia-space-2);
  font-size: var(--scia-fs-xs);
  font-weight: 600;
  line-height: 1;
  color: var(--scia-text-body);
  min-width: 0;
  cursor: default;              /* 不是控件，别给 pointer 的错觉 */
}

.layout__workspace-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ws-fg, var(--scia-primary));
  flex-shrink: 0;
}

/* 端名一律 --scia-text-body，不吃角色色：如果文字也上角色色，三端就会出现
   「蓝字/紫字/灰字」三种字重，而其中一种必须是「无色」——等于承认配色表立不住。
   文字说「是什么」，色点说「哪个」，一条信息只编码一次。 */
.layout__workspace-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 管理端菜单分组标题：与业务菜单之间拉开距离 */
.layout__menu-group {
  list-style: none;
  margin: 12px 0 4px;
  padding: 8px 10px 0;
  border-top: 1px solid var(--scia-border);
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.4px;
  color: var(--scia-text-muted);
}

/* 可点击的分组标题：扩展工具的折叠行。
   做成"点得动"的样子（hover 变色 + 右侧箭头），但不抢菜单项的视觉权重 ——
   它是"开关"不是"入口"。 */
/* 外面那层 li 只负责"占位"，不参与视觉 */
.layout__menu-group--toggle-wrap {
  list-style: none;
  margin: 0;
  padding: 0;
}

/* 从 li 换成 button 后要清掉浏览器给按钮的默认外观（灰底 / 全边框 / 居中 /
   system 字体），只保留 .layout__menu-group 给的 border-top 与内边距。 */
.layout__menu-group--toggle {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  user-select: none;
  border: 0;
  border-top: 1px solid var(--scia-border);
  background: none;
  border-radius: var(--r-0, 0);
  font: inherit;
  letter-spacing: inherit;
  color: inherit;
  text-align: left;
  transition: color 0.15s ease, background 0.15s ease;
}

.layout__menu-group--toggle:hover {
  /* 2026-12-03：原来是硬编码 rgba(29,33,41,0.04) —— 4% 墨，实测 1.07:1。 */
  color: var(--scia-text);
  background: var(--hover-wash);
}

.layout__menu-group--toggle:focus-visible {
  outline: 2px solid var(--ink-900, #16181d);
  outline-offset: 1px;
}

/* 折叠态且当前页在扩展组内：用左侧红竖标 + 加重字重告诉用户「你在这儿」。
 * 这是取消「进组自动展开」后位置感的唯一来源，不能省。
 * v2：原来还配「· 当前页名」后缀，但 196px 侧栏里它被压成「· 知…」，
 * 已移除；竖标 + 字重已足够。（S3 2026-12-02） */
.layout__menu-group--toggle[data-current="true"] {
  color: var(--scia-primary);
  font-weight: 600;
  box-shadow: inset 2px 0 0 var(--scia-primary);
}

/* 「扩展工具」四个字不许折行。
   实测 /agents（当前页名「多智能体协作」最长）时：加粗后总宽超出 1~2px，
   这个 span 自己折成两行 → 折叠行 31px 变 54px —— 比原来的溢出更糟。
   v2 起不再有 .loc-item 后缀，宽度余量更大。 */
.layout__menu-group--toggle > span:first-child {
  flex: 0 0 auto;
  white-space: nowrap;
}

/* 当前页名后缀。宽度账（216 侧栏 − 1 描边 − 24 菜单 padding − 20 折叠行 padding
   − 46「扩展工具」 − 15 count − 17 箭头 ≈ 85px 可用）：
   上限 76px，超了省略号。三点都不能少 ——
   flex item 默认 min-width:auto，不写 min-width:0 的话 ellipsis 永不生效，
   长项名会把 count 和箭头一起挤出侧栏；white-space 不加则会折行把 44px 撑到 60+，
   反而制造新的纵向溢出，白改这一轮。 */
.layout__menu-group--toggle .loc-item {
  flex: 0 1 auto;
  min-width: 0;
  max-width: 76px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  font-weight: 500;
  color: var(--scia-text-muted);
}

/* 项数：告诉用户「里面还有 6 个」，避免收起后以为没了 */
.layout__menu-group-count {
  margin-left: auto;
  padding: 0 5px;
  font-size: 11px;
  font-weight: 500;
  line-height: 15px;
  color: var(--scia-text-muted);
  background: rgba(29, 33, 41, 0.05);
  border-radius: var(--r-0, 0);
}

/* 箭头：收起时朝右，展开时朝下。旋转用 transform 而不是换字符，
   过渡才顺。 */
.layout__menu-group-arrow {
  width: 12px;
  height: 12px;
  flex: 0 0 auto;
  transition: transform 0.18s ease;
}

.layout__menu-group-arrow--open {
  transform: rotate(90deg);
}

/* ---- 菜单：项高 40px、圆角 8、左右 12px、间距 4px ---- */
.layout__menu {
  border-right: none;
  background: transparent;
  padding: 0 12px 16px;
  --el-menu-bg-color: transparent;
  --el-menu-text-color: var(--scia-text-body);
  --el-menu-hover-bg-color: var(--scia-hover-fill);
  --el-menu-active-color: var(--scia-primary);
  --el-menu-item-height: 40px;
}

/* v2：8px 圆角 → 0，14px → body 档。
 *
 * 为什么在这里改而不在 v2/layout.css 里盖：
 * scoped 的 `:deep()` 编译成 `.layout__menu[data-v-xxx] .el-menu-item` = (0,3,0)，
 * 与全局层同特异性但**按路由懒加载、更晚插入 <head>**，所以它赢。
 * 与其在全局层再加一层选择器打特异性战，不如直接改归属者 ——
 * 这条规则的作者就是本组件，改它才是消除冲突而不是叠加冲突。
 *
 * 全局层那条规则保留：它管的是「Element 默认 8px」这一层，
 * 两者各管一层，不重复。 */
.layout__menu :deep(.el-menu-item) {
  margin: 0;
  border-radius: var(--r-0, 0);
  padding: 0 26px;
  font-size: var(--fs-body, 13.5px);
  transition: background-color 200ms cubic-bezier(0.4, 0, 0.2, 1),
    color 200ms cubic-bezier(0.4, 0, 0.2, 1);
}

/* 紧凑模式：窗口高度不够时收紧菜单。
 *
 * ## 为什么需要
 *
 * 学生端收成 11+1 行后 1280×800 已经不滚。但**管理端有 14 行**
 * （11 主流程 + 3 管理）+ 1 折叠行 + 1 分组标题，1280×800 下仍溢出 29px。
 * 学长只说优化学生端，但三端机制要一致 —— 管理端滚那 29px 同样难受。
 *
 * ## 收紧什么
 *
 * 只动间距，不动字号与图标（字号一改整栏视觉权重就变了）。
 * 项高 40→36、上下 margin 4→2、菜单底部 padding 16→10：
 * 每行 44→38，省 **6px**（不是 8 —— 8 是把「高度省 4」和「margin 省 4」
 * 重复算了一次，margin 只影响相邻间距，垂直方向折叠成一份）。
 * 16 行共省 96px，够覆盖管理端的 29px，也给 768 高的屏幕留了余量。
 *
 * 用 max-height 媒体查询而不是「数菜单项」：
 * 项数是运行时的，CSS 拿不到；窗口高度是它唯一知道的约束。 */
@media (max-height: 860px) {
  .layout__menu {
    --el-menu-item-height: 36px;
    padding-bottom: 10px;
  }

  .layout__menu :deep(.el-menu-item) {
    margin: 2px 0;
  }

  .layout__menu-group {
    margin: 8px 0 3px;
    padding-top: 6px;
  }
}

.layout__menu :deep(.el-menu-item .layout__menu-icon) {
  width: 20px;
  height: 20px;
  margin-right: 10px;
  flex-shrink: 0;
}

/* 悬停：一层墨渍（2026-12-03 从 --scia-hover-fill(=paper-2) 改；
   那条规则已被 layout.css 的 `!important` 版接管，这里保留同值避免两套口径） */
.layout__menu :deep(.el-menu-item:hover) {
  background: var(--hover-wash);
  color: var(--scia-text-title);
}

/* 选中：浅靛蓝背景 + 深靛蓝文字，500 字重，禁止实心亮蓝 */
.layout__menu :deep(.el-menu-item.is-active) {
  background: var(--scia-selected-bg);
  color: var(--scia-primary);
  font-weight: 500;
}

/* ---- 顶部导航栏：64px 白底 + 1px 分割线 + 滚动磨砂 ---- */
.layout__header {
  height: 64px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  background: rgba(255, 255, 255, 0.8);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--scia-border, var(--scia-border));
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.02);
  position: sticky;
  top: 0;
  z-index: 10;
}

/* ---- 面包屑：非末级 muted 可点，末级标题色 600 ---- */
.layout__crumbs {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  min-width: 0;
}

.layout__crumb {
  color: var(--scia-text-muted, var(--scia-text-muted));
  text-decoration: none;
  transition: color 200ms cubic-bezier(0.4, 0, 0.2, 1);
  white-space: nowrap;
}

.layout__crumb:hover {
  color: var(--scia-primary, var(--scia-primary));
}

/* P2-7：面包屑只回答"我在哪"，不参与标题层级。
   原来 15/600/标题色，与页面 H1（24/600）抢视觉；现在 13/500/次要色，
   与 eyebrow（阶段）和 H1（页面名）三层彻底错开。 */
.layout__crumb--current {
  font-size: var(--scia-fs-xs);
  font-weight: 500;
  color: var(--scia-text-muted);
}

.layout__crumb-sep {
  color: var(--scia-text-disabled, var(--scia-text-disabled));
  font-size: 11.5px;
}

/* 窄屏只读标记：只占文字宽，不挤面包屑（面包屑已有 min-width:0 会自己截断） */
.layout__ro {
  flex: 0 0 auto;
  margin-left: 6px;
  padding: 0 6px;
  border-radius: var(--r-0, 0);
  background: var(--scia-hover-fill);
  color: var(--scia-text-muted, var(--scia-text-muted));
  font-size: 11px;
  line-height: 16px;
  letter-spacing: 0.3px;
}

/* ---- 起步线（新账号下一步） ----
 *
 * 一枚 24px 高的胶囊，靠 36px 内边距与面包屑分开。不占额外高度 ——
 * 顶栏本来就是 64px，这是唯一能不破坏「1280×800 单屏」的放法。
 */
.layout__seed {
  display: flex;
  align-items: center;
  flex: 0 1 auto;
  min-width: 0;
  margin-left: 18px;
  padding-right: 2px;
  border: 1px solid var(--scia-primary-border);
  border-radius: 999px;
  background: var(--scia-primary-soft);
  color: var(--scia-primary, var(--scia-primary));
}

.layout__seed-main {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 3px 4px 3px 5px;
  border: none;
  background: none;
  color: inherit;
  font-family: inherit;
  font-size: 11.5px;
  cursor: pointer;
}

.layout__seed-main:hover .layout__seed-text {
  text-decoration: underline;
}

.layout__seed-main:focus-visible {
  outline: 2px solid var(--scia-primary, var(--scia-primary));
  outline-offset: 1px;
  border-radius: 999px;
}

.layout__seed-step {
  flex: 0 0 auto;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--scia-primary, var(--scia-primary));
  color: #ffffff;
  font-size: 11px;
  line-height: 17px;
  font-weight: 500;
}

.layout__seed-text {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.layout__seed-arrow {
  flex: 0 0 auto;
  font-size: 11.5px;
}

.layout__seed-close {
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
  margin-right: 4px;
  padding: 0;
  border: none;
  border-radius: 50%;
  background: transparent;
  color: var(--scia-text-muted);
  font-size: 11.5px;
  line-height: 1;
  cursor: pointer;
}

.layout__seed-close:hover {
  background: var(--scia-selected-bg);
  color: var(--scia-primary, var(--scia-primary));
}

/* 1180 以下让位：面包屑 + 用户区已经把顶栏占满，这条提示挤进去会三段都截断 */
@media (max-width: 1180px) {
  .layout__seed {
    display: none;
  }
}

/* ---- 用户头像：圆形、浅主色底 + 主色文字 ---- */
.layout__avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: var(--scia-selected-bg, var(--scia-selected-bg));
  color: var(--scia-primary, var(--scia-primary));
  font-size: 13.5px;
  font-weight: 600;
  flex-shrink: 0;
  user-select: none;
}

.layout__user {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

/* 头像触发器：整块可点，hover 给一点反馈 */
.layout__user-trigger {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 3px 6px;
  border-radius: var(--r-0, 0);
  cursor: pointer;
  transition: background 0.15s ease;
}

.layout__user-trigger:hover {
  /* 2026-12-03：原来是硬编码 rgba(29,33,41,0.05) —— 5% 墨，在纸底上 1.09:1。
     统一走 --hover-wash（7.5%），与全站一致。 */
  background: var(--hover-wash);
}

.layout__user-trigger:focus-visible {
  outline: 2px solid var(--ink-900, #16181d);
  outline-offset: 1px;
}

/* 下拉里的账号信息：五行「标签 + 值」，左对齐。
   原来这条信息是首页底部的 info-bar，移到这儿省出 ~36px 首屏高度。 */
.layout__user-panel {
  min-width: 230px;
  padding: 8px 14px 6px;
  margin: 0;
}

.layout__user-row {
  display: flex;
  gap: 10px;
  margin: 0 0 5px;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--scia-text);
}

.layout__user-key {
  flex: 0 0 56px;
  color: var(--scia-text-muted);
}

/* 退出登录：文字按钮，深靛蓝无边框 */
.layout__logout {
  color: var(--scia-primary, var(--scia-primary));
  font-weight: 500;
}

.layout__main {
  background: var(--scia-bg, var(--scia-bg));
  /* P0-4（2026-11-20）：顶部 24 → 32，首屏更松弛。
     **这一改会联动两处写死的高度算式**，已同步补偿：
       DomainView.vue  --kg-height: calc(100vh - 384px) → 392px
       GraphPanel.vue  calc(100vh - 244px) → 252px
     那两个数是按 24px 内边距实测出来的（DomainView 注释写着「踩过两次」），
     不同步补 8px，领域知识页会立刻多出 8px 滚动条。 */
  padding: 32px 24px 24px;
  /* 原本是角色色条的定位上下文（该色条已在 P2-㉓ 删除）。
     刻意保留这一行：它现在没有使用者，但删掉会改变层叠上下文的建立方式，
     而这类回归在 11 个页面上很难验证。留下的成本是 1 行。 */
  position: relative;
}

/* ---- 汉堡按钮：桌面端不出现，只在窄屏显示 ---- */
.layout__header-left {
  display: flex;
  align-items: center;
  min-width: 0;
}

.layout__burger {
  display: none;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  margin-right: 10px;
  padding: 0;
  border: none;
  border-radius: var(--r-0, 0);
  background: transparent;
  color: var(--scia-text-body, #4b5563);
  cursor: pointer;
  flex-shrink: 0;
}

.layout__burger:hover {
  background: var(--scia-hover-fill);
}

.layout__burger:focus-visible {
  outline: 2px solid var(--scia-primary, var(--scia-primary));
  outline-offset: 1px;
}

.layout__burger svg {
  width: 20px;
  height: 20px;
}

.layout__scrim {
  display: none;
}

/* ---- 响应式：窄屏 ---- */
@media (max-width: 768px) {
  /* 侧栏改抽屉：脱离文档流，默认移出屏幕。
     原来这里写的是 width:180px，390 宽下占 46%，正文被挤成一条缝。 */
  .layout__aside {
    position: fixed;
    top: 0;
    bottom: 0;
    left: 0;
    z-index: var(--z-nav);
    width: 232px !important;
    max-width: 84vw;
    transform: translateX(-100%);
    transition: transform 0.22s ease;
    box-shadow: 8px 0 24px rgba(15, 23, 42, 0.14);
    will-change: transform;
  }

  .layout__aside.is-open {
    transform: none;
  }

  .layout__scrim {
    display: block;
    position: fixed;
    inset: 0;
    z-index: var(--z-nav-scrim);
    background: rgba(15, 23, 42, 0.38);
  }

  .layout__burger {
    display: inline-flex;
  }

  .layout__logo {
    padding: 20px 16px;
    font-size: 13.5px;
  }

  .layout__menu :deep(.el-menu-item) {
    padding: 0 16px;
    font-size: 13.5px;
  }

  .layout__user-name {
    display: none;
  }

  .layout__crumb--current {
    font-size: 13.5px;
  }

  .layout__main {
    padding: 16px;
  }
}

/* ---- 顶栏铃铛（导师留言） ---- */
.layout__badge {
  margin-right: 6px;
  /* 徽标位置（2026-12-08）
   *
   * EP 默认把 sup 定位在 `top:0; right:calc(1px + var(--el-badge-size)/2)` ——
   * 那是给「圆形头像」算的：徽标压在容器的右上外沿。
   * 但我们的容器是一个 30×30 的**图标按钮**，铃铛 svg 只有 18px，
   * 四周还各留了 6px 空白。于是徽标落在按钮的角上、离铃铛图形太远，
   * 看起来像"飘在铃铛外面的一个红点"，且上缘超出顶栏中线（截图里很明显）。
   *
   * 往里收 4px、往下压 2px，让徽标咬住铃铛的右上弧。
   * 用 `:deep` 是因为 sup 是 EP 内部节点，不带本组件的 scope id。 */
  --el-badge-size: 16px;
}

.layout__badge :deep(.el-badge__content) {
  top: 3px;
  right: 5px;
  height: 15px;
  min-width: 15px;
  padding: 0 4px;
  font-size: 11px;
  line-height: 15px;
  border: 1px solid var(--paper-0, #fff);
  border-radius: 999px;
}

/* ---- 全局搜索入口（C1）----

   三种形态，按宽度递降：
   ≥1100  「图标 + 搜索 + Ctrl K」
   <1100  只剩图标（顶栏要给面包屑和铃铛留位置）
   <768   隐藏 —— 抽屉导航已经把顶栏挤满，而且触屏没有 Ctrl+K，
          但页面内仍可通过 ⌘ 无关的按钮……这里刻意不做移动端入口：
          1280 与 1440 是本项目的验收口径，移动端是"能看"不是"能用"。 */
.layout__search-trigger {
  display: inline-flex;
  align-items: center;
  gap: var(--scia-space-1);
  /* 不允许被 flex 容器压缩：第一版没写这条，1280 下按钮被挤到只剩
     「图标 + Ctrl」一小块，而「搜索」两字被裁掉 —— 看起来像渲染 bug。
     flex 子项默认 shrink:1，顶栏空间不足时它会先让位给头像。 */
  flex: none;
  white-space: nowrap;
  height: 30px;
  padding: 0 var(--scia-space-2);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: var(--scia-radius);
  background: transparent;
  color: var(--scia-text-muted);
  font-size: var(--scia-fs-2xs);
  font-family: inherit;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}

.layout__search-trigger:hover {
  background: var(--scia-hover-fill);
  border-color: var(--scia-primary);
  color: var(--scia-primary);
}

.layout__search-trigger:focus-visible {
  outline: 2px solid var(--scia-primary);
  outline-offset: 1px;
}

.layout__search-trigger svg {
  width: 14px;
  height: 14px;
  flex: none;
}

.layout__search-hint {
  line-height: 1;
}

.layout__search-kbd {
  padding: 0 4px;
  border-radius: var(--scia-radius-tag);
  background: var(--el-fill-color);
  font-family: inherit;
  font-size: var(--scia-fs-2xs);
  line-height: 16px;
  /* 字距归零（2026-12-08）。
   *
   * 实测这里继承了 **0.22px** 的字距 —— 11px 的「Ctrl K」只有 6 个字符，
   * 0.22px × 5 个间隙 = 1.1px，在这么小的字上肉眼可见地散开，
   * 截图里读起来像 `C t r l  K`。
   *
   * 来源是 `main.css` 给 `h1–h4` 设的 `letter-spacing: 0.2px` 落到了
   * `kbd`（`font: inherit` 连带继承）。键盘提示是**等宽感的短标记**，
   * 紧凑才像"一个键"，散开就失去这个暗示。 */
  letter-spacing: 0;
  /* 快捷键标记统一用等宽字体：Ctrl / Esc / ⌘ 这类拉丁短串在等宽下宽度稳定，
   * 不会因为 K 与 Ctrl 的字面宽窄差异显得松紧不一。 */
  font-variant-numeric: tabular-nums;
}

@media (max-width: 1100px) {
  .layout__search-hint,
  .layout__search-kbd {
    display: none;
  }

  .layout__search-trigger {
    width: 30px;
    justify-content: center;
    padding: 0;
    border-color: transparent;
  }

  .layout__search-trigger svg {
    width: 18px;
    height: 18px;
  }
}

@media (max-width: 768px) {
  /* 触屏没有 Ctrl+K，顶栏在 768 以下也已经很挤 —— 隐藏而不是挤成两行 */
  .layout__search-trigger {
    display: none;
  }
}

.layout__bell {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  padding: 0;
  border: none;
  border-radius: var(--r-0, 0);
  background: transparent;
  color: var(--scia-text-body, #4b5563);
  cursor: pointer;
  transition: background 0.15s ease;
}

.layout__bell:hover {
  background: var(--scia-hover-fill);
}

.layout__bell:focus-visible {
  outline: 2px solid var(--scia-primary, var(--scia-primary));
  outline-offset: 1px;
}

.layout__bell svg {
  width: 18px;
  height: 18px;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

/* ---- 留言抽屉 ---- */
.inbox__empty {
  margin: 40px 0;
  text-align: center;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--el-text-color-secondary);
}

.inbox__list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.inbox__item {
  padding: 12px 0;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.inbox__item:last-child {
  border-bottom: none;
}

.inbox__item--done {
  opacity: 0.62;
}

.inbox__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.inbox__mentor {
  font-size: 11.5px;
  font-weight: 600;
}

.inbox__time {
  margin-left: auto;
  font-size: 11.5px;
  color: var(--el-text-color-secondary);
}

.inbox__content {
  margin: 0 0 8px;
  font-size: 13.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.inbox__foot {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
  align-items: center;
}

/* 附件列表：一行一个，标签区分来源，文件名可点下载 */
.inbox__files {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 8px 0 2px;
}

.inbox__file {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
}

.inbox__file-name {
  padding: 0;
  border: none;
  background: none;
  color: var(--el-color-primary);
  font-size: 11.5px;
  cursor: pointer;
  text-align: left;
}

.inbox__file-name:hover {
  text-decoration: underline;
}

.inbox__upload {
  margin-top: 4px;
}

/* 已回复：左侧一条竖线区分「导师说的」和「我说的」，
   不能只靠颜色——深色模式或色弱时颜色区分会失效。 */
.inbox__reply {
  margin: 0 0 8px;
  padding: 6px 0 6px 10px;
  border-left: 2px solid var(--scia-primary, var(--scia-primary));
  background: var(--scia-surface-subtle);
  border-radius: var(--r-0, 0);
}

.inbox__reply-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 3px;
}

.inbox__reply-label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-primary, var(--scia-primary));
}

.inbox__reply-text {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--scia-text-body, var(--scia-text-body));
  white-space: pre-wrap;
  word-break: break-word;
}

.inbox__reply-actions {
  display: flex;
  gap: 4px;
  margin-top: 2px;
}

.inbox__reply-form {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 8px;
}

.inbox__reply-form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
}
</style>
