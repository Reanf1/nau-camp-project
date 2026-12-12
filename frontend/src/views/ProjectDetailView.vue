<script setup lang="ts">
import { goBack } from '../utils/navigation'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listMeetings } from '../api/stage1'
import { deleteConclusion, deleteTask, getConclusions, getProject, getTasks, linkMeeting, listProjects, unlinkMeeting } from '../api/stage2'
import { errorText } from '../api/client'
import type { ConclusionOut, ProjectDetail, ProjectMeeting, ProjectOut, TaskOut } from '../types/stage2'
import type { Meeting } from '../types/stage1'
import { meetingLinkLocation, statusOptions } from '../utils/project'
import type { ItemKind } from '../utils/projectFields'
import { localMinute, meetingTime } from '../utils/meetingForm'
import { ask } from '../utils/decisions'
import { confirmDeleteProject } from '../utils/deleteProject'
import AppDialog from '../components/AppDialog.vue'
import AppSelect from '../components/AppSelect.vue'
import ProjectEditDialog from '../components/ProjectEditDialog.vue'
import ProjectItemDialog from '../components/ProjectItemDialog.vue'
import ProjectHistory from '../components/ProjectHistory.vue'
import { useDraftGuard } from '../utils/draftGuard'
import StaleItems from '../components/StaleItems.vue'
import TaskDetails from '../components/TaskDetails.vue'

const id = Number(useRoute().params.id), router = useRouter()
const project = ref<ProjectDetail>(), projects = ref<ProjectOut[]>([]), tasks = ref<TaskOut[]>([]), conclusions = ref<ConclusionOut[]>([])
const tabs = { overview: '基本情况', conclusions: '结论', tasks: '任务', history: '修改历史' }
const tab = ref<keyof typeof tabs>('overview'), loading = ref(true), busy = ref(false), error = ref('')
const editingProject = ref(false), editingItem = ref<{ kind: ItemKind; item?: TaskOut | ConclusionOut }>()
const projectForm = ref<InstanceType<typeof ProjectEditDialog>>(), itemForm = ref<InstanceType<typeof ProjectItemDialog>>()
const activeForm = computed(() => itemForm.value ?? projectForm.value)
const mayClose = useDraftGuard(computed(() => !!activeForm.value?.dirty), computed(() => !!activeForm.value?.busy),
  () => activeForm.value?.save() ?? Promise.resolve(true))
async function closeEditor() {
  if (!await mayClose()) return
  clearEditor()
}
function clearEditor() {
  editingProject.value = false
  editingItem.value = undefined
}
const opened = ref<{ kind: ItemKind; id: number }>()
const linking = ref(false), meetings = ref<Meeting[]>([]), selectedMeeting = ref<number>(), linkError = ref(''), linkBusy = ref(false)
const related = computed(() => project.value?.meetings ?? [])
const available = computed(() => meetings.value.filter(m => !related.value.some(link => link.id === m.id && link.relation_source === 'confirmed'))
  .map(m => ({ value: m.id, label: meetingTime(m) + ' · ' + m.title })))
const groups = computed(() => statusOptions.map(s => ({ ...s, tasks: tasks.value.filter(t => t.status === s.value) })))
async function load() {
  error.value = ''
  try {
    const [detail, projectTasks, projectConclusions, allProjects] = await Promise.all([getProject(id), getTasks(id), getConclusions(id), listProjects()])
    project.value = detail
    tasks.value = projectTasks
    conclusions.value = projectConclusions
    projects.value = allProjects
  } catch (cause) {
    error.value = errorText(cause)
  } finally {
    loading.value = false
  }
}
onMounted(load)
async function refreshStale(updated?: ProjectDetail) {
  if (updated) project.value = updated
  busy.value = true
  try { await load() } finally { busy.value = false }
}
async function saved() {
  clearEditor()
  await load()
}
async function removeProject() {
  if (!project.value || busy.value) return
  busy.value = true
  try {
    if (await confirmDeleteProject(project.value)) await router.push('/projects')
  } catch (cause) {
    error.value = errorText(cause)
  } finally {
    busy.value = false
  }
}
function isOpened(row: TaskOut | ConclusionOut) {
  return opened.value?.id === row.id && opened.value.kind === ('task_code' in row ? 'task' : 'conclusion')
}
function show(kind: ItemKind, entryId: number) {
  const next = kind === 'task' ? 'tasks' : 'conclusions'
  const same = tab.value === next && opened.value?.kind === kind && opened.value.id === entryId
  tab.value = next
  opened.value = same ? undefined : { kind, id: entryId }
}
async function removeItem(kind: ItemKind, item: TaskOut | ConclusionOut) {
  const name = 'task_code' in item ? item.task_code + ' · ' + item.title : item.conclusion_code + ' · ' + item.content
  if (await ask({ title: kind === 'task' ? '删除任务？' : '删除结论？', message: '「' + name + '」将从项目清单移除。修改历史会保留。', accept: '确认删除', danger: true }) !== 'accept') return
  busy.value = true
  error.value = ''
  try {
    if (kind === 'task') await deleteTask(id, item.id)
    else await deleteConclusion(id, item.id)
    await load()
  } catch (cause) {
    error.value = errorText(cause)
  } finally {
    busy.value = false
  }
}
async function openLink() {
  linking.value = true
  linkBusy.value = true
  linkError.value = ''
  selectedMeeting.value = undefined
  try {
    meetings.value = await listMeetings()
  } catch (cause) {
    linkError.value = errorText(cause)
  } finally {
    linkBusy.value = false
  }
}
async function addMeeting() {
  if (!selectedMeeting.value || linkBusy.value) return
  linkBusy.value = true
  linkError.value = ''
  try {
    project.value = await linkMeeting(id, selectedMeeting.value)
    linking.value = false
  } catch (cause) {
    linkError.value = errorText(cause)
  } finally {
    linkBusy.value = false
  }
}
async function removeMeeting(meeting: ProjectMeeting) {
  if (await ask({ title: '移除「' + meeting.title + '」的关联？', message: '移除后将撤回该会议对本项目产生的任务和结论。原会议与本项目均保留。', accept: '移除关联', danger: true }) !== 'accept') return
  busy.value = true
  error.value = ''
  try {
    project.value = await unlinkMeeting(id, meeting.id)
    await load()
  } catch (cause) {
    error.value = errorText(cause)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <button class="back-link" type="button" @click="goBack(router, '/projects')">← 返回</button>
  <p v-if="loading" class="paper empty" role="status">正在读取项目…</p>
  <p v-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重新读取项目</button></p>
  <template v-if="project">
    <header class="work-heading"><div><h1>{{ project.name }}</h1><p v-if="project.description" class="read-content">{{ project.description }}</p>
      <p class="meta work-meta"><span>创建时间 · {{ localMinute(project.created_at) }}</span><span>最后修改时间 · {{ localMinute(project.updated_at) }}</span></p></div>
      <div class="toolbar-actions"><button @click="editingProject = true">编辑项目</button><button class="quiet delete" :disabled="busy" @click="removeProject">删除项目</button></div></header>
    <StaleItems :items="project.stale_items" :disabled="busy" @refresh="refreshStale" />
    <nav class="work-tabs" aria-label="项目页签"><button v-for="(label, key) in tabs" :key="key" :aria-pressed="tab === key" @click="tab = key">{{ label }}</button></nav>
    <div v-if="tab === 'overview'" class="panel-stack overview-panels">
      <section class="paper editor-section"><div class="section-head"><h2>相关会议</h2><button class="primary" @click="openLink">＋ 关联会议</button></div>
        <p v-if="!related.length" class="meta">尚未关联会议。</p><ol v-else class="project-timeline"><li v-for="m in related" :key="m.id" class="section-head">
          <RouterLink class="text-link" :to="'/meetings/' + m.id">{{ meetingTime(m) }} · {{ m.title }}</RouterLink><span v-if="m.relation_source === 'candidate'" class="tag">待确认关联</span>
          <RouterLink v-if="m.needs_resync" class="tag amber" :to="{ path: '/meetings/' + m.id, query: { tab: 'projects' } }">核对事项归属</RouterLink>
          <button class="quiet delete" :disabled="busy" @click="removeMeeting(m)">移除关联</button></li></ol></section>
      <section class="paper editor-section"><h2>相关结论概览 <span class="count">{{ conclusions.length }}</span></h2>
        <p v-if="!conclusions.length" class="meta">暂无结论。</p>
        <div v-else class="overview-list"><button v-for="c in conclusions" :key="c.id" class="item-link" :title="c.content" @click="show('conclusion', c.id)">
          <span class="code-badge">{{ c.conclusion_code }}</span><span class="overview-text">{{ c.content }}</span></button></div></section>
      <section class="paper editor-section"><h2>下属任务概览 <span class="count">{{ tasks.length }}</span></h2>
        <div class="badges"><span v-for="g in groups" :key="g.value" class="tag">{{ g.label }} {{ g.tasks.length }}</span></div>
        <p v-if="!tasks.length" class="meta">暂无任务。</p>
        <template v-for="group in groups" :key="group.value"><div v-if="group.tasks.length" class="overview-group"><h3 class="task-group-title">{{ group.label }}</h3>
          <div class="overview-list"><button v-for="t in group.tasks" :key="t.id" class="item-link" :title="t.title" @click="show('task', t.id)">
            <span class="code-badge">{{ t.task_code }}</span><span class="overview-text">{{ t.title }}</span></button></div></div></template></section>
    </div>
    <section v-else-if="tab === 'tasks' || tab === 'conclusions'" class="paper editor-section">
      <div class="section-head"><h2>{{ tabs[tab] }}</h2><button class="primary" @click="editingItem = { kind: tab === 'tasks' ? 'task' : 'conclusion' }">＋ 新增{{ tabs[tab] }}</button></div>
      <p v-if="!(tab === 'tasks' ? tasks : conclusions).length" class="meta">暂无{{ tabs[tab] }}。</p>
      <template v-for="group in tab === 'tasks' ? groups.map(g => ({ label: g.label, rows: g.tasks })) : [{ label: '', rows: conclusions }]" :key="group.label">
        <h3 class="task-group-title" v-if="group.rows.length && group.label">{{ group.label }} <span class="count">{{ group.rows.length }}</span></h3>
        <article v-for="row in group.rows" :key="row.id" class="entry project-item" :class="'task_code' in row ? 'entry-task' : 'entry-conclusion'">
          <div class="section-head"><button class="item-link" :aria-expanded="isOpened(row)"
            :title="'task_code' in row ? row.title : row.content" @click="show('task_code' in row ? 'task' : 'conclusion', row.id)">
              <span class="item-title">{{ 'task_code' in row ? row.task_code + ' · ' + row.title : row.conclusion_code + ' · ' + row.content }}</span>
              <span class="history-hint">{{ isOpened(row) ? '▾ 收起发展过程' : '▸ 查看发展过程' }}</span></button>
            <div class="toolbar-actions"><button @click="editingItem = { kind: 'task_code' in row ? 'task' : 'conclusion', item: row }">编辑</button>
              <button class="quiet delete" :disabled="busy" @click="removeItem('task_code' in row ? 'task' : 'conclusion', row)">删除</button></div></div>
          <TaskDetails v-if="'task_code' in row" :task="row" /><p v-else-if="row.note" class="read-content">补充说明：{{ row.note }}</p>
          <span v-if="row.last_source_meeting_deleted" class="meta">来源会议已删除（{{ row.last_source_meeting_title || '原名未记录' }}）</span>
          <RouterLink v-else-if="row.last_source_meeting_id" class="text-link" :to="meetingLinkLocation(row.last_source_meeting_id, row.last_source_refs?.[0], row.last_source_minutes_item_id)">来源会议 · {{ row.last_source_meeting_title }}</RouterLink>
          <span v-else class="meta">项目内修改</span>
          <div v-if="isOpened(row)" class="item-history-panel"><h4>发展过程</h4>
            <ProjectHistory :project-id="id" :task-id="'task_code' in row ? row.id : undefined" :conclusion-id="'task_code' in row ? undefined : row.id" :revision="project.state_revision" /></div>
        </article>
      </template>
    </section>
    <section v-else class="paper editor-section"><h2>修改历史</h2><ProjectHistory :project-id="id" :revision="project.state_revision" /></section>
    <ProjectEditDialog v-if="editingProject" ref="projectForm" :project="project" :projects="projects" @close="closeEditor" @saved="saved" />
    <ProjectItemDialog v-if="editingItem" ref="itemForm" :project-id="id" :kind="editingItem.kind" :item="editingItem.item" @close="closeEditor" @saved="saved" />
    <AppDialog v-if="linking" compact title="关联会议" @cancel="!linkBusy && (linking = false)">
      <label>选择会议<AppSelect v-model="selectedMeeting" :disabled="linkBusy" label="选择会议" :options="available" placeholder="请选择尚未关联的会议" /></label>
      <p v-if="linkError" class="notice error" role="alert">{{ linkError }} <button @click="openLink">重新读取会议</button></p>
      <p v-else-if="!linkBusy && !available.length" class="meta">暂无可关联的会议。</p>
      <template #actions><button :disabled="linkBusy" @click="linking = false">取消</button><button class="primary" :disabled="linkBusy || !selectedMeeting" @click="addMeeting">确认关联</button></template>
    </AppDialog>
  </template>
</template>
