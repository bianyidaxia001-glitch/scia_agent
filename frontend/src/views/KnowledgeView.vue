<script setup lang="ts">
/**
 * 知识库（2026-11-20 新增，对应学长「先做财大的：知识库、智能体」里的「知识库」）。
 *
 * ## 为什么单独一页
 *
 * 检索能力原来散在三处：`/qa`（问答）、`/reviews`（综述）、`/domain`（图谱），
 * 打开系统的人看不出这三件事是同一个底座。这页把「检索 → 命中依据 → 图谱关联 →
 * 需要成段回答时转问答」串成一条可见的路径，也是本阶段唯一新增的页面。
 *
 * ## 与「文献库」的边界（B3-26）
 *
 * 两页都在「找文献」，但回答的问题不同：
 *
 * | 页面 | 问题 |
 * |---|---|
 * | 文献库 | **这篇文献在不在库里、题录对不对、有没有原文** |
 * | 知识库 | **库里哪一段话讲了这个事** |
 *
 * 所以文献库按「篇」组织、有导入与整理；知识库按「段」组织、只读不写。
 * 页头各写一句并互相指路 —— 不写的话用户会拿知识库当第二搜索框，
 * 然后在结果里找不到「管理」入口。
 *
 * ## 一个刻意的取舍
 *
 * **图谱关联按查询关键词查实体**，不做「按命中片段反查实体」：后者要为每段做
 * 实体对齐，成本和准确率都不划算（实体是文献级抽取，不是片段级）。
 *
 * > 「跳原文」原先是刻意不做的（那时阅读器没有 `?document=` 入参）。B3-13 补了入参、
 * > B3-26 补了 `?segment=`，所以现在**能跳且能定位到段**。
 */

import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import { useRouter } from "vue-router";

import { apiRagSearch } from "@/api/rag";
import { apiListProjects } from "@/api/library";
import { apiSearchEntities } from "@/api/domain";
import EmptyState from "@/components/EmptyState.vue";
import LoadErrorAlert from "@/components/LoadErrorAlert.vue";
import { useLoadError } from "@/composables/useLoadError";
import PageShell from "@/components/PageShell.vue";
import type {
  ResearchProject, ChunkHit, GraphEntity } from "@/types/api";

const router = useRouter();
const { loadError, resetLoadError, failLoad } = useLoadError();

const query = ref("");
const limit = ref(10);
const expand = ref(true);
/** 词表未覆盖时调大模型改写：默认关。开了会慢 1–2 秒且按次计费，演示时别默认开。 */
/* 默认开启（2026-11-27）。理由见后端 schemas/rag.py 的字段描述：
   口语化查询不开改写会排到一篇金融文献后面。用户仍可关（要低延迟时）。 */
const deepRewrite = ref(true);

/* 研究方向过滤（2026-11-22）：空串 = 全库检索。
   做成下拉而不是「开关 + 下拉」两个控件 —— 选方向本身就是「是否过滤 + 过滤哪个」，
   一个控件能表达完，知识库顶部这一行已经有两个开关和一个条数选择。 */
const projects = ref<ResearchProject[]>([]);
const projectId = ref("");

async function loadProjects(): Promise<void> {
  try {
    const data = await apiListProjects();
    projects.value = data.items.filter((item) => !item.is_archived);
  } catch {
    projects.value = []; // 方向加载失败退化为全库检索，不阻塞检索功能
  }
}

// 本页没有 onMounted（纯 setup 初始化），方向列表在建立时加载一次即可
void loadProjects();
const loading = ref(false);
const searched = ref(false);
const hits = ref<ChunkHit[]>([]);
const entities = ref<GraphEntity[]>([]);

const summary = computed(() => {
  /* P1-1 收尾：这句原来写「点右侧检索」，但检索按钮在下方输入框里，不在右侧。
     引导语只留在空态里（那边能直接指向下面的输入框）。 */
  if (!searched.value) return "尚未检索";
  return `命中 ${hits.value.length} 段 · 关联实体 ${entities.value.length} 个`;
});

/**
 * 按词查实体。
 *
 * 后端 `/domain/graph/entities?keyword=` 是**子串匹配**，整句「激光粉末床熔融 残余应力」
 * 一条都匹配不上（实测返回 0）。所以按空白/标点拆成词逐个查，再合并去重；
 * 单个词也查不到就返回空，不在前端做模糊猜测。
 */
async function lookupEntities(text: string): Promise<GraphEntity[]> {
  const words = text
    .split(/[\s,，、;；/]+/)
    .map((item) => item.trim())
    .filter((item) => item.length >= 2)
    .slice(0, 3);
  if (!words.length) return [];

  // `apiSearchEntities` 从 2026-12-09 起返回 `{ items, total }`（服务端分页）。
  // 这里只要前几条做候选词，用 `.items`；`.catch` 的兜底也要给同形状，
  // 否则 `for...of` 拿到裸数组会在类型上就报错。
  const groups = await Promise.all(
    words.map((word) =>
      apiSearchEntities({ keyword: word, limit: 10 })
        .then((paged) => paged.items)
        .catch(() => [] as GraphEntity[]),
    ),
  );
  const seen = new Set<string>();
  const merged: GraphEntity[] = [];
  for (const group of groups) {
    for (const entity of group) {
      if (seen.has(entity.id)) continue;
      seen.add(entity.id);
      merged.push(entity);
    }
  }
  return merged.slice(0, 20);
}

/**
 * 把连续的 bigram 合并成一个词，方便阅读。
 *
 * 检索用的是中文 bigram（「激光粉末床熔融」→ 激光 / 光粉 / 粉末 / 末床 / 床熔 / 熔融），
 * 直接显示会出现「末床」「床熔」这种不是词的片段，看起来像乱码。
 * 后端返回的命中词顺序就是原文顺序（`score_chunk` 按 `tokenize()` 的顺序 append），
 * 所以相邻两项若首尾重叠（后项首字 = 前项末字），说明它们来自同一段连续文字，可以合并。
 *
 * 只合并「两字纯中文」的片段，英文扩展词原样保留。
 */
const CJK_BIGRAM = /^[\u4e00-\u9fff]{2}$/;

function mergeBigrams(terms: string[]): string[] {
  const merged: string[] = [];
  for (const term of terms) {
    const prev = merged[merged.length - 1];
    const joinable =
      !!prev && CJK_BIGRAM.test(prev.slice(-2)) && CJK_BIGRAM.test(term) && prev[prev.length - 1] === term[0];
    if (joinable) {
      merged[merged.length - 1] = prev + term.slice(1);
    } else {
      merged.push(term);
    }
  }
  return merged;
}

async function search(): Promise<void> {
  const text = query.value.trim();
  if (!text) {
    ElMessage.warning("先输入要查的关键词");
    return;
  }

  loading.value = true;
  resetLoadError();
  try {
    const [rag, graph] = await Promise.all([
      apiRagSearch({
        query: text,
        limit: limit.value,
        allowExpansion: expand.value,
        deepRewrite: deepRewrite.value,
        projectId: projectId.value || null,
      }),
      lookupEntities(text),
    ]);
    hits.value = rag.items;
    entities.value = graph;
    searched.value = true;
  } catch (error) {
    failLoad(error, "检索失败");
  } finally {
    loading.value = false;
  }
}

function copyCitation(hit: ChunkHit): void {
  void navigator.clipboard
    ?.writeText(`${hit.document_title}｜${hit.citation_key}`)
    .then(() => ElMessage.success("引用键已复制"))
    .catch(() => ElMessage.warning("浏览器不允许写剪贴板，请手动选中复制"));
}

/**
 * 定位到原文那一段（B3-26）。
 *
 * ## 为什么带 `quote=`（片段原文）而不是 `segment=`（段落序号）
 *
 * 这是实测踩出来的：`document_chunks.chunk_index` 与阅读器逐段对照的段落
 * `index` **不是同一套编号** —— 前者是 RAG 分块（约 500 字一块），后者是按
 * 空行/句末切、丢掉 <20 字残片后的对照段。同一条命中 chunk_index=3，
 * 而对照模式只有 12 段、第 3 段根本不是那句话。
 *
 * 带文字过去，阅读器按「包含这段文字」找段 —— 它就是用户刚看到的那句话，
 * 不存在编号对不上的问题。
 *
 * ## 为什么截断到 40 字
 *
 * 20 字够唯一（阅读器再截到 20 做匹配），但 40 字能容忍更多空白差异；
 * 而整段 300 字会让 URL 过长（还要 encode 中文）。取 40 是两者的折中。
 */
function openSource(hit: ChunkHit): void {
  const quote = hit.snippet.replace(/^…+/, "").replace(/…+$/, "").trim().slice(0, 40);
  void router.push({
    path: "/reader",
    query: { document: hit.document_id, quote },
  });
}

function gotoQa(): void {
  void router.push({ name: "qa", query: query.value.trim() ? { q: query.value.trim() } : {} });
}
</script>

<template>
  <div class="kb">
    <!-- 页头走 Page Shell（2026-11-20 · P1-1）：h1 由 .page-head h1 接管 24/600，
         摘要压到 ≤24 字；原来那 60 字的完整说明下移到结果区顶部，
         因为「信息不丢」比「一次说完」重要，但页头只该有一句引导语。 -->
    <!-- 页头由 PageShell 渲染（B2-3）。
         右侧那串是**只读统计**不是操作，所以走 #actions-extra 而不是 primary/actions ——
         放进 actions 会让它被当成按钮收进「更多」下拉。 -->
    <PageShell
      title="知识库"
      eyebrow="文献"
      hint="找『哪一段话讲了这件事』：按片段搜正文，点开回到原文那一段。整篇文献的管理在文献库"
      flush
    >
      <template #actions-extra>
        <span class="kb__stat">{{ summary }}</span>
      </template>
    </PageShell>

    <!-- 检索条 + 通栏说明包成一组：
         说明句原来在 .kb__results 里（只在左列），把左列压下 22px、右栏却从 grid 顶部开始，
         两栏顶部不齐（违反 L2「卡片顶部对齐」），而它的文案说的又是"右侧"。
         提出来做通栏后两栏齐平、指代也成立。
         分包一层是为了不额外多出一个 32px 的 gap —— 拆成两个 flex 子项会白吃 24px。 -->
    <div class="kb__search">
    <div class="kb__bar">
      <el-input
        v-model="query"
        placeholder="例如：激光粉末床熔融 残余应力 / porosity 扫描速度"
        clearable
        @keyup.enter="search"
      >
        <template #append>
          <!-- 本页唯一主操作：检索 -->
          <el-button type="primary" :loading="loading" @click="search">检索</el-button>
        </template>
      </el-input>
      <!-- aria-label 给内部的 <input role="switch">（P3-⑲）：
           `active-text` 只是旁边的装饰文字，不会成为 input 的无障碍名称，
           所以 axe 判 critical `label`。disabled 的那个同理。
           开关标签写**效果**（能不能搜到英文）不写机制（跨语言扩展），
           aria-label 必须跟着 active-text 一起改 —— 否则可访问名里没有可见文字，
           违反「标签文字必须在可访问名里」（WCAG 2.5.3）。 -->
      <el-switch
        v-model="expand"
        class="kb__expand"
        aria-label="也搜英文"
        active-text="也搜英文"
        title="中文查询按领域词表映射为英文检索词，关掉就按原查询检索"
      />
      <el-tooltip
        content="默认开启：词表没覆盖的说法交给大模型改写，口语化提问也能查到（多约 1.4 秒、按次计费）。关掉则只走词表，更快但可能查不到"
        placement="top"
      >
        <el-switch
          v-model="deepRewrite"
          class="kb__expand"
          aria-label="让大模型改写查询"
          :disabled="!expand"
          active-text="让大模型改写查询"
        />
      </el-tooltip>
      <el-select
        v-model="projectId"
        class="kb__limit"
        aria-label="研究方向"
        title="只在某个研究方向的文献里检索；默认全库"
      >
        <el-option label="全库" value="" />
        <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
      </el-select>
      <el-select v-model="limit" class="kb__limit" aria-label="返回条数">
        <el-option :value="10" label="10 条" />
        <el-option :value="20" label="20 条" />
        <el-option :value="30" label="30 条" />
      </el-select>
      <el-button plain @click="gotoQa">转问答</el-button>
    </div>
    <p class="kb__hint">右侧是查询命中的图谱实体；需要成段回答时转到「知识库问答」。</p>
    </div>

    <LoadErrorAlert v-if="loadError" what="检索结果" :message="loadError" class="kb__error" />

    <div class="kb__body">
      <section class="kb__results is-scrollable" aria-label="检索结果">
        <!-- P1-1 修正：换成全站自研的 EmptyState（1.5px 线稿），
             原来是 Element 自带的 el-empty（灰色插画），全站 21 个文件用 EmptyState、
             只有这一页和 ExperimentView 用 el-empty，跨页风格会打架。
             这是模板页，改 2 行比之后改 5 页划算。 -->
        <!-- fill：`.kb__results` 是 flex column，空态默认只占内容高（196px / 容器 575px = 34%），
             下方留 379px 空白、"居中"居的只是自己那 196px —— 视觉上贴在上部 1/4。
             加 fill 后 flex:1 撑满，在真实空间里居中（P3-⑰）。 -->
        <EmptyState
          v-if="!hits.length && !loading"
          fill
          tone="search"
          :description="searched ? '没有命中片段，换个说法或减少限定词' : '输入关键词开始检索'"
          :hint="searched ? '' : '按词组匹配，回车即可检索'"
        />
        <article v-for="hit in hits" :key="hit.chunk_id" class="kb__hit">
          <div class="kb__hit-head">
            <span class="kb__hit-title" :title="hit.document_title">{{ hit.document_title }}</span>
            <span class="kb__hit-meta">
              {{ hit.year || "—" }} · 第 {{ hit.chunk_index + 1 }} 段 · 得分 {{ hit.score.toFixed(1) }}
            </span>
          </div>
          <p class="kb__hit-text">{{ hit.snippet }}</p>
          <div class="kb__hit-foot">
            <el-tag
              v-for="term in mergeBigrams(hit.matched_terms).slice(0, 4)"
              :key="term"
              size="small"
              type="info"
              effect="plain"
            >
              {{ term }}
            </el-tag>
            <!-- 字符范围收进 title（B3-26）：它原来是个裸数字「字符 1204–1450」，
                 对用户没有意义 —— 真正要做的是「带我去那段」。
                 数字保留在 tooltip 里，需要对账时仍能看。 -->
            <span class="kb__hit-span" :title="`片段在原文中的字符范围：${hit.char_start}–${hit.char_end}`">
              第 {{ hit.chunk_index + 1 }} 段
            </span>
            <el-button link type="primary" size="small" @click="openSource(hit)">定位到原文</el-button>
            <el-button link size="small" @click="copyCitation(hit)">复制引用键</el-button>
          </div>
        </article>
      </section>

      <aside class="kb__aside is-scrollable" aria-label="图谱关联">
        <h3 class="kb__aside-title">图谱关联实体</h3>
        <p class="kb__aside-hint">按查询关键词在图谱里找实体；点实体名进图谱页</p>
        <!-- 空态分两种：还没查 → 告诉他这里会出现什么；查了没命中 → 给下一步动作。
             用 EmptyState（compact，右栏只有 320px 宽）而不是 el-empty。 -->
        <EmptyState
          v-if="!entities.length"
          compact
          tone="inbox"
          :description="searched ? '本次查询没有匹配到图谱实体，试着换个说法' : '检索后，这里显示命中的图谱实体'"
        />
        <template v-else>
          <ul class="kb__entities">
            <li v-for="entity in entities" :key="entity.id" class="kb__entity">
              <router-link class="kb__entity-name" :to="{ name: 'graph', query: { q: entity.display_name } }">
                {{ entity.display_name }}
              </router-link>
              <span class="kb__entity-type">{{ entity.entity_type }}</span>
              <span class="kb__entity-count">提及 {{ entity.mention_count }}</span>
            </li>
          </ul>
          <!-- 实体很少时右栏会剩下大片空白，给一个去处的说明（不伪造实体、不加插画）。
               措辞用「仅匹配到」而不是「仅显示前 N 个」：列表没有截断，说"仅显示"是假话。 -->
          <p v-if="entities.length < 3" class="kb__aside-more">
            仅匹配到 {{ entities.length }} 个实体，完整图谱见
            <router-link :to="{ name: 'graph' }">知识图谱</router-link>
          </p>
        </template>
      </aside>
    </div>
  </div>
</template>

<style scoped>
/* 高度链：布局 → 本页 100% → 顶部定高 → body 撑满并各自滚动。
   不写 calc(100vh - N)：外壳已经扣过顶栏，再扣一次就是隐形滚动条（踩过两次）。

   P1-1 修正：gap 从 12px 改为 32px（= 文档 L2 的「区块间 32」），
   并把 .page-head 自带的 32px 下边距清零 —— 否则边距与 gap 叠加成 44px，
   页头→搜索栏 44、搜索栏→主体 12，一屏两种节奏。
   原则：**这个页面只有一个节奏来源**，就是这里的 gap。 */
.kb {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-6);
  min-height: 0;
}

/* 页头样式由全局 Page Shell（.page-head / .page-eyebrow / .page-sub）承担，
   原来这里的 .kb__head / .kb__title / .kb__desc 三份规则已删（P1-1）——
   18/500 的标题与 13px 说明正是这次要消掉的「每页一套页头」。 */

/* 页头右侧的统计：轻量的一行灰字，不抢主标题 */
.kb__stat {
  flex: none;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* 通栏一行说明（原页头 60 字里被压缩掉的那句）：
   从结果区里提出来，两栏顶部才能齐平；间距由 .kb__search 的 gap 负责。 */
.kb__hint {
  flex: none;
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-muted);
}

/* 检索条 + 通栏说明：一个 flex 子项，内部 8px，不额外吃 .kb 的 32px gap */
.kb__search {
  display: flex;
  flex-direction: column;
  gap: var(--scia-space-2);
}

.kb__bar {
  display: flex;
  gap: var(--scia-space-3);   /* 12px：原来写 10px 是自创值，文档只允许 4/8/12/16/24/32 */
  align-items: center;
}

/* 检索按钮是全页唯一主操作，不该被 append 槽的灰底和 20px 内边距稀释成"陷进去"的样式。
   Element 的 append 槽默认 background: var(--el-fill-color-light)（现指向 sunken #f7f8fa）
   + padding: 0 20px + 分隔线。这里把槽清空，让主色实心按钮和输入框拼成一个整体。 */
.kb__bar :deep(.el-input-group__append) {
  background: transparent;
  border: none;
  padding: 0;
  box-shadow: none;
}

/* 但清空槽子还不够：Element 还有一条
     .el-input-group__append .el-button { background: transparent; border-color: transparent;
                                          color: inherit; margin: -10px -20px }
   （特异性 0,2,0，压过 .el-button--primary 的 0,1,0）。两件事同时发生：
     ① 按钮渲染成「透明底 + 从槽继承来的灰字」，截图里就是个灰字标签；
     ② margin 的 -20px 是用来抵消槽子原来那 20px 内边距的，槽子清零后它反而把按钮
        往右拽出 20px —— 实测按钮右边缘 832 超出输入组右边缘 812，压在开关上。
   所以这条 (0,3,0) 必须同时把颜色和 margin 都接管。 */
/* v2：主色底 + 右侧圆角 → 墨黑直角。
 * 输入框与按钮拼在一起时，圆角只在一侧会让整个组合读成「胶囊搜索框」；
 * 直角则读成「表格里的一个格子」，与稿纸一致。 */
.kb__bar :deep(.el-input-group__append .el-button) {
  margin: 0;
  background: var(--ink-900, #16181d);
  border-color: var(--ink-900, #16181d);
  color: var(--paper-0, #fff);
  border-radius: var(--r-0, 0);
  font-family: var(--ff-sans, inherit);
  font-size: var(--fs-label, 11.5px);
}

.kb__bar :deep(.el-input-group__append .el-button:hover) {
  /* 2026-12-03：深色按钮 hover 改提亮（ink-hover 只有 1.09:1，看不见）。 */
  background: var(--ink-lift);
  border-color: var(--ink-lift);
  color: var(--paper-0, #fff);
}

.kb__limit {
  width: 96px;
  flex: none;
  /* 与同一行其他控件对齐到 32px（2026-12-08）
   *
   * 这一行（`.kb__bar`）里原有三种高度：
   *   el-input__wrapper  36（默认档，被 `.kb__bar` 的输入组撑起来）
   *   el-button          36（「转问答」，没写 size）
   *   el-select__wrapper 32（EP 的 select 默认就是 32，与 button 的默认 36 不同）
   *
   * 实测同一行上沿齐、两个下拉的下沿缩进 4px，读起来像「下拉没对齐」。
   * 这里把整行统一到 32：更紧凑，且与全站 `.toolbar` 的口径一致。
   * 用 `:deep` 是因为 wrapper 是 EP 内部节点。 */
  --el-component-size: 32px;
}

/* 整行统一到 32（含输入组与按钮），只在本页生效 */
.kb__bar :deep(.el-input__wrapper),
.kb__bar :deep(.el-select__wrapper) {
  min-height: 32px;
}

.kb__bar :deep(.el-button:not(.el-button--small):not(.el-button--large)) {
  height: 32px;
}

.kb__expand {
  flex: none;
}

.kb__error {
  flex: none;
}

.kb__body {
  flex: 1;
  min-height: 0;
  display: grid;
  /* 右栏 320px（文档要求 320–360）：原来 300px 偏窄，
     实体名 + 类型标签 + 提及数三项在 300 里经常挤到换行。 */
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: var(--scia-space-3);
}

/* 窄屏（≤900）：右栏 320px 是硬宽，390 宽下把左栏压到只剩 30px ——
   实测空态文字被挤成竖排（一行一两个字）、检索条溢出 184px。
   改成上下堆叠，每栏给最小高度，整体纵向滚。 */
@media (max-width: 900px) {
  .kb__body {
    grid-template-columns: minmax(0, 1fr);
    grid-auto-rows: minmax(320px, auto);
    overflow-y: auto;
  }

  /* 检索条一行放不下：输入组 + 两个开关 + 条数下拉 + 转问答。
     让输入组独占一行，其余换行排。 */
  .kb__bar {
    flex-wrap: wrap;
  }

  .kb__bar :deep(.el-input-group) {
    flex: 1 1 100%;
  }
}

.kb__results {
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 4px;
}

/* v2：命中项是「列表条目」，用左竖线而不是四边框。
 * 一屏可能有 10 条命中，每条都描边就是 10 个小盒子。 */
.kb__hit {
  border: none;
  border-left: 2px solid var(--rule-strong, #c9c9c1);
  border-radius: var(--r-0, 0);
  padding: 8px 12px 8px 10px;
  background: transparent;
  transition: border-color 140ms ease, background-color 140ms ease;
}

.kb__hit:hover {
  border-left-color: var(--ink-600, #3d434b);
  background: var(--hover-wash);
}

.kb__hit-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.kb__hit-title {
  font-size: var(--fs-body, 13.5px);
  font-weight: var(--fw-normal, 400);
  color: var(--ink-900, #16181d);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kb__hit-meta {
  flex: none;
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

.kb__hit-text {
  margin: 6px 0 8px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--scia-text-body);
  display: -webkit-box;
  -webkit-line-clamp: 3;
  line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.kb__hit-foot {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.kb__hit-span {
  font-size: 11.5px;
  color: var(--scia-text-muted);
  margin-left: auto;
}

/* v2：边框圆角卡 → 上墨线区块。
 * 保留 flex（空态垂直居中依赖它）与底部 24px 安全区，只换外观。 */
.kb__aside {
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  border: none;
  border-top: 1px solid var(--ink-900, #16181d);
  border-radius: var(--r-0, 0);
  padding: 10px 0 24px;
  background: transparent;
}

.kb__aside-title {
  margin: 0 0 2px;
  font-size: var(--fs-label, 11.5px);
  font-weight: var(--fw-bold, 600);
  letter-spacing: 0.02em;
  color: var(--ink-600, #3d434b);
}

/* 空态占满右栏剩余高度并自居中：EmptyState 本身是 flex + justify-content:center，
   给它 flex:1 就会在卡片里垂直居中，而不是顶在上面留 350px 空白。 */
.kb__aside :deep(.empty-state) {
  flex: 1;
}

.kb__aside-hint {
  margin: 0 0 8px;
  font-size: var(--fs-micro, 11px);
  line-height: 1.6;
  color: var(--ink-400, #6b7178);
}

.kb__entities {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

/* P1 收尾 · 密度：纵向 padding 接 --scia-list-pad-row（8/5/2），横向保持 0。
   注意这几行**会变松**（guide 档 20.8 → 36.8px）——那是有意的：
   20.8px 的行高在触控上偏小，加纵向留白比加横向更合理。别当回归改回去。 */
.kb__entity {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: var(--scia-list-pad-row, 8px) 0;
  font-size: 11.5px;
}

.kb__entity-name {
  color: var(--scia-primary);
  text-decoration: none;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kb__entity-name:hover {
  text-decoration: underline;
}

.kb__entity-type {
  flex: none;
  font-size: 11px;
  color: var(--scia-text-muted);
  border: 1px solid var(--scia-border);
  border-radius: var(--r-0, 0);
  padding: 0 4px;
}

.kb__entity-count {
  flex: none;
  margin-left: auto;
  font-size: 11px;
  color: var(--scia-text-muted);
}

/* 实体少于 3 个时，补一句「去哪儿看完整图谱」，把右栏的空白变成下一步 */
.kb__aside-more {
  margin: 10px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}

.kb__aside-more a {
  color: var(--scia-primary);
  text-decoration: none;
}

.kb__aside-more a:hover {
  text-decoration: underline;
}
</style>
