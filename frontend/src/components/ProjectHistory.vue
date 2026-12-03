<script setup lang="ts">
import AppSelect from './AppSelect.vue'
import { ref, watch } from 'vue'
import { getHistory, getTaskHistory } from '../api/stage2'
import { errorText } from '../api/client'
import type { ChangeOut, TaskOut } from '../types/stage2'
import { changeLabels, decisionStates } from '../utils/project'
import { localMinute } from '../utils/meetingForm'
import ChangeDiff from './ChangeDiff.vue'
import ProjectSources from './ProjectSources.vue'
const props = defineProps<{ projectId: number; tasks: TaskOut[]; initialTask?: number; revision: number }>()
const taskId = ref(props.initialTask), rows = ref<ChangeOut[]>([]), loading = ref(false), error = ref('')
let seq = 0
async function load() {
  const turn = ++seq
  loading.value = true; error.value = ''
  try {
    const list = taskId.value ? await getTaskHistory(taskId.value) : await getHistory(props.projectId)
    if (seq === turn) rows.value = list
  } catch (cause) { if (seq === turn) error.value = errorText(cause) }
  finally { if (seq === turn) loading.value = false }
}
watch([taskId, () => props.revision], load, { immediate: true })
</script>
<template>
  <section class="paper editor-section"><div class="section-head"><h2>发展过程</h2><label>查看范围<AppSelect v-model="taskId" label="查看范围"
      :options="[{ value: undefined, label: '全部已生效变更' }, ...tasks.map(t => ({ value: t.id, label: t.task_code + ' · ' + t.title }))]" /></label></div>
    <p v-if="loading" role="status" class="meta">正在读取变更历史…</p>
    <p v-else-if="error" role="alert" class="notice error">{{ error }} <button @click="load">重试</button></p>
    <p v-else-if="!rows.length" class="meta">暂无已生效变更。</p>
    <article v-for="row in !loading && !error ? rows : []" :key="row.entity_type + '-' + row.id" class="entry">
      <div class="section-head"><h3>{{ changeLabels[row.change_type] ?? '变更' }} · {{ row.after_snapshot?.title || row.before_snapshot?.title || (row.entity_type === 'task' ? '任务' : '事实') }}</h3>
        <span class="tag" :class="{ amber: row.status === 'withdrawn' }">{{ decisionStates[row.status] }}</span></div>
      <p class="meta">{{ row.resolved_at ? localMinute(row.resolved_at) : '时间未记录' }}</p><p class="read-content">{{ row.change_reason }}</p>
      <ChangeDiff :kind="row.entity_type" :before="row.before_snapshot" :after="row.after_snapshot" />
      <ProjectSources :refs="row.source_refs" />
    </article>
  </section>
</template>
