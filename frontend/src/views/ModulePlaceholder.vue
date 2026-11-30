<script setup lang="ts">
defineProps<{ title: string; phase: string }>()
</script>

<template>
  <section class="paper placeholder">
    <h1>{{ title }}</h1>
    <p>{{ phase }}开放此模块。</p>
    <RouterLink class="button" to="/meetings">返回会议列表</RouterLink>
  </section>
</template>
