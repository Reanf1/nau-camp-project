<script setup lang="ts">
import ProgressBar from './ProgressBar.vue'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isNavigationFailure, NavigationFailureType, useRouter } from 'vue-router'
import { listBackgroundTasks } from '../api/stage2'
import { errorText } from '../api/client'
import type { BackgroundTaskOut } from '../types/stage2'
import { pollingInterval, queue, queueChange, taskActive, taskFailure, taskLocation, taskProgress, taskStatus } from '../utils/backgroundTasks'
import AppDialog from './AppDialog.vue'

const router = useRouter(), open = ref(false), error = ref(''), loaded = ref(false)
let timer: ReturnType<typeof setTimeout>, turn = 0
async function refresh() {
  const current = ++turn
  clearTimeout(timer)
  try {
    const result = await listBackgroundTasks()
    if (turn === current) { queue.value = result; error.value = ''; loaded.value = true }
  } catch (cause) { if (turn === current) error.value = errorText(cause) }
  finally {
    if (turn === current) timer = setTimeout(refresh, open.value || queue.value.active_count ? pollingInterval : 45000)
  }
}
onMounted(refresh)
watch([open, queueChange], refresh)
onBeforeUnmount(() => { ++turn; clearTimeout(timer) })
async function visit(task: BackgroundTaskOut) {
  const to = taskLocation(task)
  if (!to) return
  try {
    const failure = await router.push(to)
    // 已在目标页也算到达；用户取消或另一次导航抢先时保持抽屉打开。
    if (!failure || isNavigationFailure(failure, NavigationFailureType.duplicated)) open.value = false
  } catch { error.value = '暂时无法打开会议，请重试。' }
}
</script>
<template>
  <button class="system-badge" aria-haspopup="dialog" :aria-expanded="open" @click="open = true">任务队列
    <b v-if="queue.active_count" class="queue-count">{{ queue.active_count }}</b></button>
  <AppDialog v-if="open" title="任务队列" drawer @cancel="open = false">
    <p v-if="error" class="notice error" role="alert">{{ error }} <button @click="refresh">重新读取</button></p>
    <p v-else-if="!queue.tasks.length" class="meta">{{ loaded ? '暂无后台任务。' : '正在读取任务…' }}</p>
    <article v-for="task in queue.tasks" :key="task.id" class="project-event queue-event">
      <div class="section-head"><button v-if="task.meeting_id" class="item-link" :title="task.title" @click="visit(task)">{{ task.title }}</button>
        <strong v-else>草稿{{ task.title }}</strong><span class="tag">{{ taskStatus[task.status] }}</span></div>
      <p v-if="task.status === 'failed'" class="field-error">{{ taskFailure(task) }}</p>
      <ProgressBar v-else-if="taskActive(task)" :label="taskProgress(task)" :task="task" />
    </article>
  </AppDialog>
</template>
