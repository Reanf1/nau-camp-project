<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { getProjectProgress } from '../api/stage2'
import { errorText } from '../api/client'
import type { ProjectProgress } from '../types/stage2'
import { meetingTime } from '../utils/meetingForm'
import { statusOptions } from '../utils/project'
import { namedOptions } from '../utils/selectOptions'
import AppSelect from './AppSelect.vue'
import ProjectEvents from './ProjectEvents.vue'
import TaskDetails from './TaskDetails.vue'
const props = defineProps<{ meetingId: number }>()
const emit = defineEmits<{ allocate: [] }>()
const progress = ref<ProjectProgress>(), selected = ref<number>(), loading = ref(false), error = ref('')
const before = computed(() => progress.value?.before_meeting), current = computed(() => progress.value?.current_meeting_changes)
const groups = computed(() => [...statusOptions, { value: null, label: '状态未记录' }].map(s =>
  ({ ...s, tasks: before.value?.tasks.filter(t => t.status === s.value) ?? [] })).filter(s => s.tasks.length))
let seq = 0
async function load(id?: number) {
  const turn = ++seq
  selected.value = id; loading.value = true; error.value = ''
  try {
    const value = await getProjectProgress(props.meetingId, id)
    if (turn === seq) { progress.value = value; selected.value = value.selected_project_id ?? undefined }
  } catch (cause) { if (turn === seq) error.value = errorText(cause) }
  finally { if (turn === seq) loading.value = false }
}
onMounted(() => load())
</script>
<template>
  <div class="panel-stack">
    <label class="project-picker">查看项目<AppSelect :model-value="selected" label="查看项目" :options="namedOptions(progress?.linked_projects ?? [])"
      :disabled="loading || !progress?.linked_projects.length" placeholder="暂无关联项目" @update:model-value="load" /></label>
    <p v-if="loading" class="meta" role="status">正在读取项目进度…</p>
    <p v-else-if="error" class="notice error" role="alert">{{ error }} <button @click="load(selected)">重试</button></p>
    <div v-else-if="!selected" class="paper empty"><h2>本场会议尚未关联项目</h2><p>确认会议事项归属后，可以查看对应项目的进展。</p><button @click="emit('allocate')">前往事项归属</button></div>
    <template v-else-if="before && current">
      <section class="paper editor-section"><h2>本场会议带来的变化</h2>
        <p v-if="current.project_created_in_meeting" class="tag">本场会议新建了该项目</p><p v-else-if="current.meeting_linked" class="tag">本场会议关联了该项目</p>
        <h3>结论变化</h3><ProjectEvents :events="current.conclusion_changes" />
        <h3>任务变化</h3><ProjectEvents :events="current.task_changes" />
      </section>
      <section class="paper editor-section"><h2>截止本次会议前的项目发展</h2>
        <h3>相关会议</h3><ol v-if="before.prior_meetings.length" class="project-timeline"><li v-for="m in before.prior_meetings" :key="m.id">
          <RouterLink class="text-link" :to="'/meetings/' + m.id">{{ meetingTime(m) }} · {{ m.title }}</RouterLink></li></ol>
        <p v-else class="meta">截止本次会议前，该项目暂无更早的会议进展。</p>
        <h3>结论变化</h3><p v-if="!before.conclusions.length" class="meta">会前暂无结论。</p>
        <article v-for="c in before.conclusions" :key="c.id" class="entry entry-conclusion"><strong>{{ c.conclusion_code }} · {{ c.content || '结论内容未记录' }}</strong>
          <p v-if="c.note" class="read-content">{{ c.note }}</p><details class="item-history-panel"><summary>查看发展过程</summary><ProjectEvents :events="c.steps" /></details></article>
        <h3>任务变化</h3><p v-if="!groups.length" class="meta">会前暂无任务。</p>
        <div v-for="group in groups" :key="group.label" class="task-group"><h4 class="task-group-title">{{ group.label }} <span class="count">{{ group.tasks.length }}</span></h4>
          <article v-for="t in group.tasks" :key="t.id" class="entry entry-task"><strong>{{ t.task_code }} · {{ t.title || '任务名称未记录' }}</strong><TaskDetails :task="t" />
            <details class="item-history-panel"><summary>查看发展过程</summary><ProjectEvents :events="t.steps" /></details></article></div>
      </section>
    </template>
  </div>
</template>
