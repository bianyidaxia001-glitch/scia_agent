<script setup lang="ts">
/** 认证页左右分屏外壳：左品牌展示区 + 右表单区。
 *
 * 登录 / 注册共用，保证两页视觉一致；<768px 隐藏左栏，表单居中。
 * 表单内容通过默认插槽传入，本组件不含任何业务逻辑。
 */

interface Feature {
  title: string;
  desc: string;
  /** 24 视窗线性图标路径 */
  icon: string;
}

const FEATURES: Feature[] = [
  {
    title: "RAG 知识库",
    desc: "文献入库自动切块，问答与综述逐句标注来源片段",
    icon: "M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5zM4 17.5h16M8 7h8M8 10.5h5",
  },
  {
    title: "多智能体协作",
    desc: "主控 Agent 拆解任务，专职 Agent 分工执行全程留痕",
    icon: "M12 2v3M12 19v3M2 12h3M19 12h3M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2",
  },
  {
    title: "文献简报",
    desc: "按时间窗聚合检索命中，生成可逐条复核的推荐理由",
    icon: "M5 3h14a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM8 8h8M8 12h8M8 16h5",
  },
];
</script>

<template>
  <div class="auth-shell">
    <!-- 左栏：品牌展示 -->
    <aside class="auth-brand">
      <div class="auth-brand__glow" aria-hidden="true" />
      <div class="auth-brand__inner">
        <div class="auth-brand__logo">
          <!-- 品牌 Logo：四角星 + 星芒 -->
          <svg viewBox="0 0 32 32" aria-hidden="true">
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

        <!-- P3-1：标语降为 p —— 原来登录/注册页各有 2 个 h1（标语 + 表单标题），
             全页唯一 H1 应是表单标题。样式由 .auth-brand__slogan 承担，视觉零变化。 -->
        <p class="auth-brand__slogan">面向研究生课题组的科研协作平台</p>
        <p class="auth-brand__desc">
          从文献检索到综述生成，从 IDR 评估到多智能体协作，把科研流程里重复而琐碎的部分交给系统。
        </p>

        <ul class="auth-brand__features">
          <li v-for="item in FEATURES" :key="item.title" class="auth-feature">
            <span class="auth-feature__icon">
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <path :d="item.icon" />
              </svg>
            </span>
            <span class="auth-feature__text">
              <strong class="auth-feature__title">{{ item.title }}</strong>
              <span class="auth-feature__desc">{{ item.desc }}</span>
            </span>
          </li>
        </ul>
      </div>
    </aside>

    <!-- 右栏：表单区（去厚重边框，靠留白与分隔线分层） -->
    <main class="auth-panel">
      <div class="auth-panel__inner">
        <slot />
      </div>
    </main>
  </div>
</template>

<style scoped>
.auth-shell {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 0.85fr);
  min-height: 100vh;
  background: var(--scia-surface, #ffffff);
}

/* ---- 左品牌区：浅色渐变 + 极淡光斑 ---- */
.auth-brand {
  position: relative;
  overflow: hidden;
  display: flex;
  align-items: center;
  padding: 56px clamp(32px, 6vw, 88px);
  background: linear-gradient(150deg, var(--scia-primary-soft) 0%, var(--scia-bg) 55%, var(--scia-surface-sunken) 100%);
  border-right: 1px solid var(--scia-border, var(--scia-border));
}

.auth-brand__glow {
  position: absolute;
  top: -18%;
  left: -12%;
  width: 70%;
  height: 70%;
  border-radius: 50%;
  /* 裁决 D：光斑保留，alpha .09 → .06。
     文档 L0 说「背景只允许两级、不加渐变」，但 P1 又要「登录 = 左侧品牌声明」——
     拍板的折中是只调淡不删。.06 在浅底上还能看出有光，又不至于抢标题。 */
  background: radial-gradient(circle, rgba(37, 99, 235, 0.06) 0%, transparent 68%);
  pointer-events: none;
}

.auth-brand__inner {
  position: relative;
  max-width: 460px;
}

.auth-brand__logo {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 17px;
  font-weight: 600;
  letter-spacing: 0.3px;
  color: var(--scia-text-title, var(--scia-text-title));
}

.auth-brand__logo svg {
  width: 26px;
  height: 26px;
  color: var(--scia-primary, var(--scia-primary));
  flex-shrink: 0;
}

.auth-brand__slogan {
  margin: 32px 0 0;
  /* P3-1：30 越出 24 的阶梯顶。**上限必须写字面值 24px**：
     --scia-fs-xl 是 20，写成 clamp(22, 2.4vw, 20) 时 min>max → 浏览器按 min 取 22。 */
  font-size: clamp(22px, 2.4vw, 24px);
  font-weight: 600;
  line-height: 1.45;
  letter-spacing: 0.2px;
  color: var(--scia-text-title, var(--scia-text-title));
}

.auth-brand__desc {
  margin: 14px 0 0;
  font-size: 13.5px;
  line-height: 1.75;
  color: var(--scia-text-body, var(--scia-text-body));
}

.auth-brand__features {
  margin: 32px 0 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.auth-feature {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.auth-feature__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: var(--scia-radius);   /* P3-1：9 不在 12/8/6 三档内 */
  background: rgba(255, 255, 255, 0.85);
  border: 1px solid var(--scia-border, var(--scia-border));
  color: var(--scia-primary, var(--scia-primary));
  flex-shrink: 0;
}

.auth-feature__icon svg {
  width: 18px;
  height: 18px;
}

.auth-feature__text {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.auth-feature__title {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--scia-text-title, var(--scia-text-title));
}

.auth-feature__desc {
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

/* ---- 右表单区 ---- */
.auth-panel {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 48px clamp(24px, 5vw, 64px);
  background: var(--scia-surface, #ffffff);
}

.auth-panel__inner {
  width: 100%;
  max-width: 380px;
}

/* ---- 窄屏：隐藏品牌区，表单居中 ---- */
@media (max-width: 768px) {
  .auth-shell {
    grid-template-columns: 1fr;
  }

  .auth-brand {
    display: none;
  }

  .auth-panel {
    min-height: 100vh;
    padding: 32px 24px;
    background: linear-gradient(180deg, var(--scia-surface-subtle) 0%, var(--scia-bg) 100%);
  }
}
</style>
