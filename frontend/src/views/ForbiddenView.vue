<script setup lang="ts">
import { useRouter } from "vue-router";

const router = useRouter();
</script>

<template>
  <el-result icon="warning" title="403 无权访问" sub-title="您的角色没有访问该页面的权限，本次尝试已记录到审计日志。">
    <template #extra>
      <el-button type="primary" @click="router.push('/')">返回工作台</el-button>
    </template>
  </el-result>
</template>
