<script setup lang="ts">
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";

import { apiRegister } from "@/api/auth";
import { ApiRequestError } from "@/api/http";
import AuthLayout from "@/components/AuthLayout.vue";

const router = useRouter();
const formRef = ref<FormInstance>();
const submitting = ref(false);
const errorMessage = ref("");
const successMessage = ref("");

const form = reactive({
  full_name: "",
  email: "",
  username: "",
  password: "",
  confirmPassword: "",
});

const rules: FormRules = {
  full_name: [{ required: true, message: "请输入真实姓名", trigger: "blur" }],
  email: [
    { required: true, message: "请输入邮箱", trigger: "blur" },
    { type: "email", message: "邮箱格式不正确", trigger: "blur" },
  ],
  username: [
    { required: true, message: "请输入用户名", trigger: "blur" },
    { min: 3, max: 32, message: "用户名长度为 3—32 个字符", trigger: "blur" },
  ],
  password: [
    { required: true, message: "请输入密码", trigger: "blur" },
    { min: 8, message: "密码不得少于 8 位", trigger: "blur" },
    {
      validator: (_rule, value: string, callback) => {
        if (!/[A-Za-z]/.test(value) || !/\d/.test(value)) {
          callback(new Error("密码必须同时包含字母和数字"));
          return;
        }
        callback();
      },
      trigger: "blur",
    },
  ],
  confirmPassword: [
    { required: true, message: "请再次输入密码", trigger: "blur" },
    {
      validator: (_rule, value: string, callback) => {
        if (value !== form.password) {
          callback(new Error("两次输入的密码不一致"));
          return;
        }
        callback();
      },
      trigger: "blur",
    },
  ],
};

async function handleSubmit(): Promise<void> {
  errorMessage.value = "";
  successMessage.value = "";

  const valid = await formRef.value?.validate().catch(() => false);
  if (valid !== true) {
    return;
  }

  submitting.value = true;
  try {
    const result = await apiRegister({
      full_name: form.full_name,
      email: form.email,
      username: form.username,
      password: form.password,
    });
    successMessage.value = result.message;
    ElMessage.success("注册申请已提交");
  } catch (error) {
    errorMessage.value =
      error instanceof ApiRequestError ? error.message : "提交失败，请稍后重试";
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <AuthLayout>
    <h1 class="auth-card__title">注册申请</h1>
    <p class="auth-card__subtitle">提交后需管理员审核，审核通过即可登录</p>

    <el-alert
      v-if="errorMessage !== ''"
      :title="errorMessage"
      type="error"
      show-icon
      :closable="false"
      style="margin-bottom: 16px"
    />
    <el-alert
      v-if="successMessage !== ''"
      :title="successMessage"
      type="success"
      show-icon
      :closable="false"
      style="margin-bottom: 16px"
    />

    <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
      <el-form-item label="真实姓名" prop="full_name">
        <el-input v-model="form.full_name" placeholder="请输入真实姓名" />
      </el-form-item>
      <el-form-item label="邮箱" prop="email">
        <el-input v-model="form.email" placeholder="用于接收简报与通知" />
      </el-form-item>
      <el-form-item label="用户名" prop="username">
        <el-input v-model="form.username" placeholder="3—32 个字符" />
      </el-form-item>
      <el-form-item label="密码" prop="password">
        <el-input
          v-model="form.password"
          type="password"
          show-password
          placeholder="至少 8 位，含字母与数字"
        />
      </el-form-item>
      <el-form-item label="确认密码" prop="confirmPassword">
        <el-input
          v-model="form.confirmPassword"
          type="password"
          show-password
          placeholder="请再次输入密码"
        />
      </el-form-item>

      <el-button
        type="primary"
        size="large"
        style="width: 100%; margin-top: 4px"
        :loading="submitting"
        @click="handleSubmit"
      >
        提交申请
      </el-button>
    </el-form>

    <div class="auth-card__footer">
      已有账号？
      <el-button link type="primary" @click="router.push({ name: 'login' })">返回登录</el-button>
    </div>
  </AuthLayout>
</template>

<style scoped>
.auth-card__title {
  margin: 0 0 4px;
  font-size: 30px;
  font-weight: 600;
  letter-spacing: 0.2px;
  color: var(--scia-text-title, var(--scia-text-title));
}

.auth-card__subtitle {
  margin: 0 0 24px;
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
