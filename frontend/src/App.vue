<script setup lang="ts">
import zhCn from "element-plus/es/locale/lang/zh-cn";
</script>

<template>
  <!-- Element Plus 按需引入后，全局语言配置从 app.use(ElementPlus, { locale })
       移到 el-config-provider（分页器「共 X 条」、日期选择器等都要用语言包）。 -->
  <el-config-provider :locale="zhCn">
    <router-view />
  </el-config-provider>
</template>
