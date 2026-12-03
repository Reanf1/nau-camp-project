<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getFacts, getProject, getTasks, listProjects } from '../api/stage2'
import { errorText } from '../api/client'
import type { FactOut, ProjectDetail, ProjectOut, TaskOut } from '../types/stage2'
import type { Meeting } from '../types/stage1'
import { factStatuses, factTypes, metricLabel, taskStatuses } from '../utils/project'
import { localMinute } from '../utils/meetingForm'
import { actionFieldText } from '../utils/minutesDraft'
import { confirmDeleteProject } from '../utils/deleteProject'
import { useDraftGuard } from '../utils/draftGuard'
import ProjectEditDialog from '../components/ProjectEditDialog.vue'
import ProjectChangeDialog from '../components/ProjectChangeDialog.vue'
import ProjectReviewPanel from '../components/ProjectReviewPanel.vue'
import ProjectHistory from '../components/ProjectHistory.vue'
import MeetingDialog from '../components/MeetingDialog.vue'
import TaskMigrationDialog from '../components/TaskMigrationDialog.vue'

const id = Number(useRoute().params.id), router = useRouter()
const project = ref<ProjectDetail>(), projects = ref<ProjectOut[]>([]), tasks = ref<TaskOut[]>([]), facts = ref<FactOut[]>([])
const loading = ref(true), error = ref(''), removing = ref(false), edit = ref(false), meetingOpen = ref(false)
const change = ref<{ kind?: 'task' | 'fact'; id?: number }>(), migrating = ref<number>(), historyTask = ref<number>()
const migrationTask = computed(() => tasks.value.find(t => t.id === migrating.value))
const meetingDialog = ref<InstanceType<typeof MeetingDialog>>()
useDraftGuard(computed(() => meetingOpen.value && !!meetingDialog.value?.dirty), computed(() => !!meetingDialog.value?.busy),
  () => meetingDialog.value?.save() ?? Promise.resolve(true))
const tabs = { tasks: '任务清单', facts: '事实、数字与风险', meetings: '关联会议与更新', history: '发展过程' }
const tab = ref<keyof typeof tabs>('tasks'), reviewMeeting = ref<number>()
const resync = computed(() => project.value?.meetings.filter(m => m.needs_resync) ?? [])
async function load() {
  error.value = ''
  try {
    const [p, t, f, all] = await Promise.all([getProject(id), getTasks(id), getFacts(id), listProjects()])
    project.value = p; tasks.value = t; facts.value = f; projects.value = all
  } catch (cause) { error.value = errorText(cause) }
  finally { loading.value = false }
}
onMounted(load)
async function updated() { change.value = undefined; migrating.value = undefined; edit.value = false; await load() }
async function remove() {
  if (!project.value) return
  removing.value = true
  try { if (await confirmDeleteProject(project.value)) await router.push('/projects') }
  catch (cause) { error.value = errorText(cause) }
  finally { removing.value = false }
}
function showHistory(tid?: number) { historyTask.value = tid; tab.value = 'history' }
async function meetingSaved(meeting: Meeting, next: 'close' | 'generate' | 'open') {
  meetingOpen.value = false
  if (next === 'close') await load()
  else await router.push({ path: '/meetings/' + meeting.id, query: next === 'generate' ? { generate: '1' } : {} })
}
</script>
<template>
  <RouterLink class="back-link" to="/projects">← 返回项目列表</RouterLink>
  <p v-if="loading" class="paper empty" role="status">正在读取项目…</p>
  <p v-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重新读取项目</button></p>
  <template v-if="project">
    <header class="work-heading"><div><h1>{{ project.name }}</h1><p class="meta">{{ project.description }}</p>
      <p class="meta work-meta"><span>创建时间 · {{ localMinute(project.created_at) }}</span><span>最后修改时间 · {{ localMinute(project.updated_at) }}</span></p></div>
      <div class="toolbar-actions"><button @click="edit = true">编辑项目</button><button class="quiet delete" :disabled="removing" @click="remove">删除项目</button>
        <button @click="change = {}">人工补录 / 更正</button><button class="primary" @click="meetingOpen = true">＋ 新建关联会议</button></div></header>
    <p v-if="resync.length" class="notice amber">{{ resync.length }} 场关联会议需要重新比对。
      <button @click="tab = 'meetings'; reviewMeeting = resync[0].id">查看待同步会议</button></p>
    <div class="work-tabs" aria-label="项目页签"><button v-for="(label, key) in tabs" :key="key" :aria-pressed="tab === key"
      @click="key === 'history' ? showHistory() : tab = key">{{ label }}</button></div>
    <section v-if="tab === 'tasks' || tab === 'facts'" class="paper editor-section">
      <h2>{{ tabs[tab] }} <span class="count">{{ (tab === 'tasks' ? tasks : facts).length }}</span></h2>
      <p v-if="!(tab === 'tasks' ? tasks : facts).length" class="meta">暂无记录，可在关联会议中确认变更，或通过人工补录添加。</p>
      <article v-for="row in tab === 'tasks' ? tasks : facts" :key="row.id" class="entry">
        <div class="section-head"><h3>{{ 'task_code' in row ? row.task_code : row.fact_code }} · {{ row.title }}</h3>
          <span class="tag">{{ 'task_code' in row ? taskStatuses[row.status] : factStatuses[row.status] }}</span></div>
        <template v-if="'task_code' in row">
          <p v-if="row.description" class="read-content">{{ row.description }}</p>
          <dl class="action-meta"><div><dt>负责人</dt><dd>{{ actionFieldText(row.owner, row.owner_status) }}</dd></div>
            <div><dt>截止时间</dt><dd>{{ actionFieldText(row.due_time_display || row.due_date, row.due_date_status) }}</dd></div></dl>
          <p v-if="row.progress_note">最新进展：{{ row.progress_note }}</p>
        </template>
        <template v-else><p class="meta">{{ factTypes[row.fact_type] }} <span v-if="row.metric_key" class="tag" :title="row.metric_key">{{ metricLabel(row.metric_key, row.title) }}</span></p>
          <p class="read-content">{{ row.current_value }}</p><p v-if="row.conflict_notes" class="notice amber">冲突说明：{{ row.conflict_notes }}</p></template>
        <div class="section-head"><span v-if="row.last_source_meeting_deleted" class="meta">来源会议已删除（{{ row.last_source_meeting_title || '原名未记录' }}）</span>
          <RouterLink v-else-if="row.last_source_meeting_id" class="text-link" :to="'/meetings/' + row.last_source_meeting_id">来源会议 · {{ row.last_source_meeting_title || '查看会议' }}</RouterLink>
          <span v-else class="meta">人工补录</span>
          <div class="toolbar-actions"><button @click="change = { kind: 'task_code' in row ? 'task' : 'fact', id: row.id }">更正</button>
            <template v-if="'task_code' in row"><button @click="showHistory(row.id)">任务历史</button><button @click="migrating = row.id">迁移任务</button></template></div></div>
      </article>
    </section>
    <section v-if="tab === 'meetings'" class="panel-stack">
      <div class="paper editor-section"><h2>关联会议与更新</h2><p v-if="!project.meetings.length" class="meta">暂无关联会议。</p>
        <article v-for="m in project.meetings" :key="m.id" class="entry"><div class="section-head"><h3>{{ m.title }}</h3>
          <span class="tag">{{ m.relation_source === 'candidate' ? '候选关联' : '已确认关联' }}</span></div>
          <div class="toolbar-actions"><span v-if="m.needs_resync" class="tag amber">需要重新比对</span>
            <RouterLink class="button" :to="{ path: '/meetings/' + m.id, query: { tab: 'projects', project: String(id) } }">查看会议与事项归属</RouterLink>
            <button v-if="m.relation_source === 'confirmed'" @click="reviewMeeting = m.id">查看项目更新</button></div></article>
      </div>
      <ProjectReviewPanel v-if="project.meetings.some(m => m.id === reviewMeeting && m.relation_source === 'confirmed') && reviewMeeting" :key="reviewMeeting" :project-id="id" :meeting-id="reviewMeeting" @resolved="load" />
    </section>
    <ProjectHistory v-if="tab === 'history'" :key="historyTask ?? 'all'" :project-id="id" :tasks="tasks" :initial-task="historyTask" :revision="project.state_revision" />
    <ProjectEditDialog v-if="edit" :project="project" :projects="projects" @close="edit = false" @saved="updated" />
    <ProjectChangeDialog v-if="change" :project="project" :tasks="tasks" :facts="facts" :initial-kind="change.kind" :initial-id="change.id" @close="change = undefined" @saved="updated" @refresh="load" />
    <TaskMigrationDialog v-if="migrationTask" :task="migrationTask" :project="project" :projects="projects" @close="migrating = undefined" @saved="updated" @refresh="load" />
    <MeetingDialog v-if="meetingOpen" ref="meetingDialog" :default-project-id="id" @close="meetingOpen = false" @saved="meetingSaved" />
  </template>
</template>
