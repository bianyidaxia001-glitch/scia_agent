<script setup lang="ts">
import { ElMessage } from "element-plus";
import { onBeforeUnmount, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";

import { ApiRequestError } from "@/api/http";
import AuthLayout from "@/components/AuthLayout.vue";
import { useAuthStore } from "@/stores/auth";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();

const form = reactive({ email: "", password: "" });
const submitting = ref(false);
const errorMessage = ref(route.query.reason === "expired" ? "登录已过期，请重新登录" : "");

/**
 * 限流倒计时（R14，2026-12-03）。
 *
 * 后端 429 会带 `Retry-After` 秒数。只把这句中文提示丢出来是不够的 ——
 * 用户看到「请 15 分钟后再试」只会反复点，每点一次多一条 429 审计。
 * 这里把它做成秒级倒计时，倒计时归零前禁用提交按钮。
 *
 * 为什么要禁用按钮而不是只提示：按钮亮着就一定会被点。
 */
const lockRemain = ref(0);
let lockTimer: ReturnType<typeof setInterval> | null = null;

function startLock(seconds: number): void {
  stopLock();
  lockRemain.value = Math.max(1, Math.ceil(seconds));
  lockTimer = setInterval(() => {
    lockRemain.value -= 1;
    if (lockRemain.value <= 0) stopLock();
  }, 1000);
}

function stopLock(): void {
  if (lockTimer !== null) {
    clearInterval(lockTimer);
    lockTimer = null;
  }
  lockRemain.value = 0;
}

/** 秒 → 「14 分 32 秒」；不足一分钟只显示秒，避免出现「0 分 32 秒」 */
function formatRemain(total: number): string {
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m > 0 ? `${m} 分 ${s} 秒` : `${s} 秒`;
}

onBeforeUnmount(stopLock);

async function handleSubmit(): Promise<void> {
  if (lockRemain.value > 0) return; // 倒计时期间直接忽略，不发请求
  /* 2026-12-21 端到端实测补：提交中直接忽略。
     按钮同时挂了 native-type="submit"（表单 submit 会再进一次本函数）与 @click，
     正常鼠标点击靠 loading 重渲染禁用按钮只发 1 次请求；但同一 tick 内被触发两次
     （程序化 click / 扩展脚本 / 极快的回车+点击）会发出 2 个 POST /auth/login、
     写 2 条登录审计。有这道闸就与渲染时机无关。 */
  if (submitting.value) return;
  errorMessage.value = "";

  if (form.email === "" || form.password === "") {
    errorMessage.value = "请输入邮箱与密码";
    return;
  }

  submitting.value = true;
  try {
    await auth.login({ email: form.email, password: form.password });
    ElMessage.success("登录成功");
    const redirect = route.query.redirect;
    await router.replace(typeof redirect === "string" && redirect !== "" ? redirect : "/");
  } catch (error) {
    if (error instanceof ApiRequestError) {
      // 429：message 里已含「请 N 分钟后再试」，再叠一个倒计时
      if (error.retryAfterSeconds !== undefined && error.retryAfterSeconds > 0) {
        startLock(error.retryAfterSeconds);
      }
      errorMessage.value = error.message;
    } else {
      errorMessage.value = "登录失败，请稍后重试";
    }
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <AuthLayout>
    <h1 class="auth-card__title">登录</h1>
    <p class="auth-card__subtitle">使用课题组分发的账号进入系统</p>

    <el-alert
      v-if="errorMessage !== ''"
      :title="errorMessage"
      type="error"
      show-icon
      :closable="false"
      style="margin-bottom: 16px"
    />

    <!-- 限流倒计时：独立一条，不与错误信息混在一起 ——
         「密码错了」和「被锁了」是两件事，混着显示会让用户以为密码一直错 -->
    <el-alert
      v-if="lockRemain > 0"
      :title="`尝试过于频繁，请 ${formatRemain(lockRemain)} 后重试`"
      type="warning"
      show-icon
      :closable="false"
      style="margin-bottom: 16px"
    />

    <el-form label-position="top" @submit.prevent="handleSubmit">
      <el-form-item label="邮箱">
        <el-input
          v-model="form.email"
          data-testid="login-email"
          size="large"
          placeholder="请输入注册邮箱"
          autocomplete="username"
        />
      </el-form-item>
      <el-form-item label="密码">
        <el-input
          v-model="form.password"
          data-testid="login-password"
          type="password"
          size="large"
          placeholder="请输入密码"
          show-password
          autocomplete="current-password"
          @keyup.enter="handleSubmit"
        />
      </el-form-item>
      <!-- native-type=submit：表单里的主按钮应该是提交按钮，
           这样「在任一输入框按回车」和「聚焦按钮按回车」都能提交（S4-3 键盘可达）。
           Element 默认 native-type=button，回车不会触发 form 的 submit。 -->
      <el-button
        type="primary"
        native-type="submit"
        size="large"
        data-testid="login-submit"
        style="width: 100%; margin-top: 4px"
        :loading="submitting"
        :disabled="lockRemain > 0"
        @click="handleSubmit"
      >
        {{ lockRemain > 0 ? `请等待 ${formatRemain(lockRemain)}` : "登录" }}
      </el-button>
    </el-form>

    <div class="auth-card__footer">
      还没有账号？
      <el-button link type="primary" @click="router.push({ name: 'register' })">
        提交注册申请
      </el-button>
    </div>
    <el-text type="info" size="small">
      注册后需管理员审核通过才能登录，未审核账号无法接收任何简报。
    </el-text>
  </AuthLayout>
</template>

<style scoped>
/* 认证页表单排版：标题左对齐、留白克制 */
.auth-card__title {
  margin: 0 0 4px;
  font-size: 30px;
  font-weight: 600;
  letter-spacing: 0.2px;
  color: var(--scia-text-title, var(--scia-text-title));
}

.auth-card__subtitle {
  margin: 0 0 28px;
  font-size: 11.5px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

.auth-card__footer {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--scia-border, var(--scia-border));
  font-size: 11.5px;
  color: var(--scia-text-body, var(--scia-text-body));
}
</style>
