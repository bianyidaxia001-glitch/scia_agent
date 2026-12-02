<script setup lang="ts">
import { ElMessage } from "element-plus";
import { reactive, ref } from "vue";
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

async function handleSubmit(): Promise<void> {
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
    errorMessage.value =
      error instanceof ApiRequestError ? error.message : "登录失败，请稍后重试";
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
        @click="handleSubmit"
      >
        登录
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
