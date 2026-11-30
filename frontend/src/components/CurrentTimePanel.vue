<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { errorText } from '../api/client'
import { fetchCurrentTime } from '../api/time'

const synced = ref<{ clock: number; local: number; timezone: string }>()
const now = ref(Date.now())
const error = ref('')
let tick: number, calibration: number
const display = computed(() => {
  const anchor = synced.value
  if (!anchor) return '时间未同步'
  // 以服务器返回的当地钟面为锚点，避免用户所在时区影响显示。
  return new Date(anchor.clock + now.value - anchor.local).toISOString().slice(11, 19)
})
async function sync() {
  try {
    const info = await fetchCurrentTime()
    now.value = Date.now()
    synced.value = { clock: Date.parse(info.date + 'T' + info.time + 'Z'), local: now.value, timezone: info.timezone }
    error.value = ''
  } catch (cause) { error.value = errorText(cause) }
}
onMounted(() => {
  void sync()
  tick = window.setInterval(() => { now.value = Date.now() }, 1000)
  calibration = window.setInterval(sync, 30_000)
})
onBeforeUnmount(() => { window.clearInterval(tick); window.clearInterval(calibration) })
</script>

<template>
  <button class="clock" :title="error || '服务器时间 UTC' + (synced?.timezone ?? '') + '，点击校准'" @click="sync">
    <span aria-hidden="true">◷</span> {{ display }}
  </button>
</template>
