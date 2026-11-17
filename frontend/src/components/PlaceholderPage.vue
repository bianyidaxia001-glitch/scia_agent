<script setup lang="ts">
/**
 * 未开发页面的统一占位。
 *
 * 为什么单独抽一个组件，而不是每个 View 各写一份 el-empty：
 * 7 个新页面在交付前会被不同的人陆续填上实现。占位阶段如果各写一套，
 * 一是文案口径不统一（有的写「建设中」有的写「敬请期待」），
 * 二是替换实现时容易漏掉自己那份的样式，导致有的页面留白有的页面有卡片。
 *
 * 这里的文案是**给演示和验收看的**，不是给开发看的：
 * 讲清楚「这个页面将来做什么」比写「功能开发中」有用——演示时被点到不至于哑口无言。
 */
interface Props {
  /** 菜单名，例：「科研选题」 */
  title: string;
  /** 这个页面要解决的问题，一两句话 */
  description: string;
  /** 计划提供的能力清单 */
  features?: string[];
  /** 负责这一页的人，例：「组员 B」 */
  owner?: string;
  /** 依赖的公共能力，例：['services/llm_json.py'] */
  dependsOn?: string[];
}

withDefaults(defineProps<Props>(), {
  features: () => [],
  owner: "",
  dependsOn: () => [],
});
</script>

<template>
  <div class="placeholder">
    <div class="placeholder__card">
      <div class="placeholder__badge">待开发</div>
      <h2 class="placeholder__title">{{ title }}</h2>
      <p class="placeholder__desc">{{ description }}</p>

      <div v-if="features.length > 0" class="placeholder__section">
        <h3 class="placeholder__label">计划提供</h3>
        <ul class="placeholder__list">
          <li v-for="item in features" :key="item">{{ item }}</li>
        </ul>
      </div>

      <div v-if="owner !== '' || dependsOn.length > 0" class="placeholder__meta">
        <span v-if="owner !== ''" class="placeholder__meta-item">
          <span class="placeholder__meta-key">负责</span>{{ owner }}
        </span>
        <span v-if="dependsOn.length > 0" class="placeholder__meta-item">
          <span class="placeholder__meta-key">依赖</span>{{ dependsOn.join("、") }}
        </span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.placeholder {
  padding: 24px 0;
}

.placeholder__card {
  max-width: 640px;
  padding: 32px;
  background: var(--scia-surface, #ffffff);
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--scia-radius-card, 12px);
  box-shadow: var(--scia-shadow-card, 0 1px 2px rgba(0, 0, 0, 0.03));
}

.placeholder__badge {
  display: inline-block;
  padding: 2px 10px;
  font-size: 12px;
  font-weight: 500;
  color: var(--scia-text-muted, var(--scia-text-muted));
  background: var(--scia-hover-fill, var(--scia-hover-fill));
  border-radius: 999px;
}

.placeholder__title {
  margin: 12px 0 8px;
  font-size: 20px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
  letter-spacing: -0.01em;
}

.placeholder__desc {
  margin: 0;
  font-size: 14px;
  line-height: 1.7;
  color: var(--scia-text-body, var(--scia-text-body));
}

.placeholder__section {
  margin-top: 24px;
  padding-top: 20px;
  border-top: 1px solid var(--scia-border, var(--scia-border));
}

.placeholder__label {
  margin: 0 0 10px;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
  color: var(--scia-text-muted, var(--scia-text-muted));
  text-transform: uppercase;
}

.placeholder__list {
  margin: 0;
  padding-left: 20px;
}

.placeholder__list li {
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--scia-text-body, var(--scia-text-body));
}

.placeholder__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  margin-top: 24px;
  padding-top: 16px;
  border-top: 1px dashed var(--scia-border, var(--scia-border));
}

.placeholder__meta-item {
  font-size: 12.5px;
  color: var(--scia-text-body, var(--scia-text-body));
}

.placeholder__meta-key {
  margin-right: 6px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}
</style>
