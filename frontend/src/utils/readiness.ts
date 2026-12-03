/**
 * 依赖就绪状态 → 界面文案。
 *
 * ## 为什么单独抽出来（2026-12-03）
 *
 * 原来这段逻辑写在 `HomeView.vue` 的 computed 里，没有任何测试。
 * 结果两个 bug 一起上线，陌生人 clone 后首页第一句就是
 * 「依赖服务 **其他服务、其他服务** 暂不可用」——
 * 而实际所有演示功能都能用。
 *
 * 两个 bug 都是「纯判断错」，不需要渲染就能验：
 *   1. `SERVICE_LABELS[name] ?? "其他服务"` —— 未知 key 全部撞成同一个词。
 *      后端返回 5 个 key，前端只映射了 2 个，剩下的全变「其他服务」。
 *   2. `OPTIONAL_DEPS` 只登记了 `redis`，漏了 `llm_key` 与 `redis_enabled`。
 *      于是「没配 Key」被渲染成「服务挂了」。
 *
 * 抽成纯函数的判据是：**只要它能在不渲染的前提下用输入输出说清，就抽出来测。**
 * 留在 computed 里只能靠挂载组件 + mock API 才测得到，成本高十倍，
 * 而这个项目 90% 的缺陷恰恰出在「纯逻辑判断」上。
 */

/** 后端 `/readyz` 的 checks 原始键 → 中文名 */
export const SERVICE_LABELS: Record<string, string> = {
  database: "数据库",
  redis: "定时任务队列",
  // 不是独立依赖，是 redis 的状态位。保留映射是为了后端版本不一致时不出英文。
  redis_enabled: "定时任务队列",
  storage: "文件存储",
  llm_key: "模型 Key",
};

/**
 * 三态。
 *
 * - `ok`    依赖可用
 * - `idle`  配置上就是关的，不是故障（Redis 未启用、模型 Key 未配）
 * - `error` 配了但不可用（库连不上、存储不可写）
 *
 * 两态不够：「未启用」和「异常」对用户的含义完全不同 ——
 * 前者不用管，后者要看日志。原来两者都显示「未启用」。
 */
export type ServiceState = "ok" | "idle" | "error";

export interface ServiceRow {
  name: string;
  label: string;
  state: ServiceState;
}

/**
 * checks → 界面行。
 *
 * 关键：**过滤掉 `redis_enabled`**。
 * 后端把它和真正的依赖混在同一个 `checks` 对象里，但它是 `redis` 的状态说明。
 * 照 key 画行会得到两行都在说 Redis，且一行「正常」一行「未启用」，同屏矛盾。
 *
 * @param checks 后端 `/readyz` 的 `checks`，缺失时传空对象
 */
export function toServiceRows(
  checks: Record<string, boolean> | null | undefined
): ServiceRow[] {
  const src = checks ?? {};
  const rows: ServiceRow[] = [];

  for (const [name, ok] of Object.entries(src)) {
    if (name === "redis_enabled") continue; // 并入下面的 redis 行

    let state: ServiceState;
    if (name === "redis" && src.redis_enabled === false) {
      // ⚠️ 这条必须在 `ok` 判断**之前**：
      // 未启用 Redis 时后端的 `redis` 也是 true（`check_redis` 在未启用时直接返回 True），
      // 先判 ok 会让它显示「正常」，与旁边的「未启用」自相矛盾。
      state = "idle";
    } else if (ok) {
      state = "ok";
    } else if (DEGRADABLE.has(name)) {
      // 后端明确承认「缺席也能用」的项，false 表示没配，不是坏了。
      // 判据见下方 DEGRADABLE 的注释。
      state = "idle";
    } else {
      state = "error";
    }

    rows.push({ name, label: SERVICE_LABELS[name] ?? name, state });
  }
  return rows;
}

/**
 * 后端承认「缺席也能用」的项。
 *
 * 判据不是「这项重不重要」，而是**后端 `/readyz` 自己怎么说**：
 *
 *     app/api/health.py：`llm_key` 为 false 时**整体仍按就绪处理降级**
 *                       （浏览已有数据不受影响，不该让容器重启或让演示中断）
 *
 * 后端承认可缺席、前端却判成故障 → 首页会把「没配 Key」说成「服务挂了」。
 * 这正是 2026-12-03 修掉的第二个 bug。
 *
 * ⚠️ 加新依赖时，先看后端 `hard_ready` 那一行是怎么算的：
 *     `hard_ready = database and redis and storage`
 * 只有出现在里面的，才算 blocking（`error`）。不在里面的，登记到这里。
 */
const DEGRADABLE = new Set(["llm_key"]);

/**
 * 顶部那句人话。
 *
 * 三档语气：
 *   error  → 「依赖服务 X 暂不可用」（真故障）
 *   idle   → 「X 未启用，问答、综述、检索等功能不受影响」（**不提故障**）
 *   ok     → 「所有依赖服务运行正常」
 *
 * 措辞用「未启用」而不是「未启动」：`llm_key` 缺席是压根没配，
 * 不是服务起不来。说「未启动」会让人去找一个不存在的进程。
 *
 * 未知 key 的兜底是**原样显示英文**，不是固定词 ——
 * 固定词会让多个未知项撞成「其他服务、其他服务」。
 * 英文不好看，但能照着日志排查。
 */
export function describeReadiness(
  checks: Record<string, boolean> | null | undefined
): string {
  const rows = toServiceRows(checks);
  const bad = rows.filter((r) => r.state === "error");
  const idle = rows.filter((r) => r.state === "idle");

  if (bad.length > 0) {
    return `依赖服务 ${bad.map((r) => r.label).join("、")} 暂不可用，其余功能不受影响`;
  }
  if (idle.length > 0) {
    return `${idle.map((r) => r.label).join("、")} 未启用，问答、综述、检索等功能不受影响`;
  }
  return "所有依赖服务运行正常，可以开始今天的检索与写作";
}
