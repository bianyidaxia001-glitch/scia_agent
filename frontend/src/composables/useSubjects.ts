/**
 * 取学科列表（前端唯一数据源）。
 *
 * ## 为什么要有这个 composable
 *
 * 改造前前端在两个地方各写死一份：
 *
 *     LibraryView.vue:243   const SUBJECTS = ["金融经济", "材料科学"];
 *     TopicView.vue:97      const SUBJECTS = ["金融经济", "材料科学"];
 *
 * 两处注释还都写着「与另一处保持一致」——**靠注释维持一致性就是会不一致**。
 * 而且加一个学科要改两处、重新构建、重新发布。
 *
 * 现在改成从 `/domain/ontology` 的 `ontologies` 字段拿。后端注册表加了学科，
 * 前端下拉自动出现，**不改代码**。
 *
 * ## 为什么不用 pinia store
 *
 * 学科列表要在组件挂载时就用（下拉渲染），放 store 要先 await 一次登录态。
 * 用模块级缓存 + 返回 ref 更简单：同一页面多个组件用同一份数据，
 * 首个组件触发请求，其余等同一个 promise（避免并发重复请求）。
 *
 * ## 失败时怎么办
 *
 * **返回空数组，不回退到硬编码的「金融经济/材料科学」**。
 * 回退硬编码会让「加学科」在接口挂掉时静默失效，而且那种失效看起来像
 * 「本来就没这个学科」。空数组至少能让人看出「没取到」。
 */

import { ref } from "vue";

import { apiGetOntologyList, type OntologySummary } from "@/api/domain";

/** 模块级缓存：整个应用共享一份，避免每个组件各拉一次。 */
const subjects = ref<string[]>([]);
const ontologies = ref<OntologySummary[]>([]);
const loaded = ref(false);
const loading = ref(false);
let inflight: Promise<void> | null = null;

async function load(force = false): Promise<void> {
  if (loaded.value && !force) return;
  if (inflight && !force) return inflight;

  loading.value = true;
  inflight = (async () => {
    try {
      const list = await apiGetOntologyList();
      ontologies.value = list;
      // 学科名 = 各本体的 subject_tags 展开去重。
      // 顺序按注册表顺序：专用学科在前、兜底在后（后端保证），
      // 这样下拉里第一个是「材料科学」而不是空泛的「通用」。
      const names: string[] = [];
      for (const item of list) {
        for (const tag of item.subject_tags ?? []) {
          if (!names.includes(tag)) names.push(tag);
        }
      }
      subjects.value = names;
      loaded.value = true;
    } catch {
      // 见模块注释：不回退硬编码
      subjects.value = [];
      ontologies.value = [];
    } finally {
      loading.value = false;
      inflight = null;
    }
  })();
  return inflight;
}

/**
 * 学科列表（含加载函数）。
 *
 * ```ts
 * const { subjects, ensureLoaded } = useSubjects();
 * onMounted(() => ensureLoaded());
 * ```
 */
export function useSubjects() {
  return {
    subjects,
    ontologies,
    loading,
    loaded,
    ensureLoaded: load,
    /** 强制重取（加了学科之后用） */
    refresh: () => load(true),
  };
}

/** 仅测试用：重置模块级缓存，避免用例互相污染。 */
export function __resetSubjectsCache(): void {
  subjects.value = [];
  ontologies.value = [];
  loaded.value = false;
  loading.value = false;
  inflight = null;
}
