<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { BackgroundTaskOut } from '../types/stage2'
import type { DecisionProgress } from '../types/stage3'

const props = defineProps<{ label: string; task?: BackgroundTaskOut; stage?: DecisionProgress['stage'] }>()
const start = Date.now(), now = ref(start)
const elapsed = computed(() => Math.max(0, Math.floor((now.value - (Date.parse(props.task?.started_at ?? props.task?.created_at ?? '') || start)) / 1000)))
const measured = computed(() => !!props.task && props.task.progress_total > 1)
const percent = computed(() => {
  if (props.stage === 'succeeded' || props.task?.status === 'succeeded') return 100
  if (props.stage === 'verifying') return 94
  if (props.task?.status === 'queued') return 0
  if (props.stage === 'preparing') return 6
  if (props.task && measured.value) return Math.min(99, Math.max(0, Math.round(100 * props.task.progress_current / props.task.progress_total)))
  // 单段模型调用没有可测量的完成率，估算值上限留给服务端核对与发布。
  return Math.min(88, Math.round(12 + 76 * (1 - Math.exp(-elapsed.value / 30))))
})
const estimated = computed(() => !measured.value && percent.value > 0 && percent.value < 94)
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => {
  watch(() => percent.value === 100, done => {
    clearInterval(timer)
    if (!done) timer = setInterval(() => { now.value = Date.now() }, 500)
  }, { immediate: true })
})
onBeforeUnmount(() => clearInterval(timer))
</script>
<template>
  <div class="operation-progress" role="progressbar" :aria-label="label" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="percent"
    :aria-valuetext="label + '，' + (estimated ? '约 ' : '') + percent + '%'">
    <div class="section-head"><strong>{{ label }}</strong><small>{{ estimated ? '约 ' : '' }}{{ percent }}% · 已耗时 {{ elapsed }} 秒</small></div>
    <div class="progress-track"><span :style="{ width: percent + '%' }"></span></div>
  </div>
</template>
<style scoped>
.operation-progress { margin-block: .85rem; padding: .7rem .85rem; background: #edf3e9; border-radius: 5px; font-size: .88rem; }
.operation-progress small { white-space: nowrap; font-variant-numeric: tabular-nums; }
.progress-track { height: .48rem; margin-top: .5rem; overflow: hidden; border-radius: 1rem; background: #c5d6c6; }
.progress-track span { display: block; height: 100%; background: #397556; border-radius: inherit; transition: width .45s ease-out; }
@media (prefers-reduced-motion: reduce) { .progress-track span { transition: none; } }
</style>
