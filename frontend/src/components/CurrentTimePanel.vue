<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { fetchCurrentTime } from '../api/time'
import type { TimeInfo } from '../types'

/** 自动重新校准的间隔（毫秒） */
const SYNC_INTERVAL = 30_000

const info = ref<TimeInfo | null>(null)
const loading = ref(false)
const error = ref('')
const syncedAt = ref<Date | null>(null)

// 以上一次后端返回的时间戳为基准，本地每秒推进，避免每秒打一次接口
const elapsedMs = ref(0)

let tickTimer: number | undefined
let syncTimer: number | undefined

const pad = (value: number) => String(value).padStart(2, '0')

const display = computed(() => {
  if (!info.value) return null
  const date = new Date(info.value.timestamp * 1000 + elapsedMs.value)
  return {
    time: `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`,
    date: `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`,
    weekday: `星期${'日一二三四五六'[date.getDay()]}`,
  }
})

async function sync(): Promise<void> {
  loading.value = true
  try {
    info.value = await fetchCurrentTime()
    elapsedMs.value = 0
    syncedAt.value = new Date()
    error.value = ''
  } catch (err) {
    error.value = (err as Error).message
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void sync()
  tickTimer = window.setInterval(() => {
    elapsedMs.value += 1000
  }, 1000)
  syncTimer = window.setInterval(() => {
    void sync()
  }, SYNC_INTERVAL)
})

onBeforeUnmount(() => {
  if (tickTimer) window.clearInterval(tickTimer)
  if (syncTimer) window.clearInterval(syncTimer)
})
</script>

<template>
  <section class="clock-panel">
    <div class="clock-head">
      <div>
        <p class="clock-label">服务器当前时间</p>
        <p class="clock-hint">数据来自后端接口，本地每秒走时，每 30 秒自动校准</p>
      </div>
      <el-button type="primary" :loading="loading" @click="sync">刷新</el-button>
    </div>

    <el-skeleton v-if="!display && loading" :rows="2" animated />

    <div v-else-if="display" class="clock-body">
      <div class="clock-time">{{ display.time }}</div>
      <div class="clock-date">{{ display.date }} {{ display.weekday }}</div>
    </div>

    <el-empty v-else description="暂无时间数据" :image-size="80" />

    <div v-if="info" class="clock-meta">
      <el-tag size="small" type="info" effect="plain">GET /api/v1/time</el-tag>
      <el-tag size="small" type="success" effect="plain">时区 {{ info.timezone }}</el-tag>
      <span class="clock-sync">上次同步 {{ syncedAt?.toLocaleTimeString('zh-CN') }}</span>
    </div>

    <el-alert
      v-if="error"
      class="clock-error"
      type="error"
      :closable="false"
      show-icon
      :title="`获取时间失败：${error}`"
      description="请确认后端已在 8000 端口启动：uvicorn app.main:app --port 8000"
    />
  </section>
</template>
