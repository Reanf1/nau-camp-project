<script setup lang="ts">
import { ref, watch } from 'vue'
import type { EventOut } from '../types/stage2'
import { getConclusionHistory, getHistory, getTaskHistory } from '../api/stage2'
import { errorText } from '../api/client'
import ProjectEvents from './ProjectEvents.vue'
const props = defineProps<{ projectId: number; taskId?: number; conclusionId?: number; revision: number }>()
const events = ref<EventOut[]>([]), busy = ref(false), error = ref('')
let turn = 0
async function load() {
  const current = ++turn
  busy.value = true; error.value = ''
  try {
    const list = props.taskId ? await getTaskHistory(props.taskId) : props.conclusionId ? await getConclusionHistory(props.conclusionId) : await getHistory(props.projectId)
    // 单条发展过程从早到晚阅读，项目总历史保留后端的倒序。
    if (current === turn) events.value = props.taskId || props.conclusionId
      ? list.slice().sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at) || a.id - b.id) : list
  } catch (cause) { if (current === turn) error.value = errorText(cause) }
  finally { if (current === turn) busy.value = false }
}
watch(() => [props.projectId, props.taskId, props.conclusionId, props.revision], load, { immediate: true })
</script>
<template>
  <div class="item-history"><p v-if="busy" class="meta" role="status">正在读取修改记录…</p>
    <p v-else-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重试</button></p>
    <ProjectEvents v-else :events="events" /></div>
</template>
