<script setup lang="ts">
import AppSelect from '../components/AppSelect.vue'
import { namedOptions } from '../utils/selectOptions'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { deleteMeeting, listMeetings } from '../api/stage1'
import { listProjects } from '../api/stage2'
import type { ProjectOut } from '../types/stage2'
import { speechLabels } from '../utils/audio'
import { errorText } from '../api/client'
import type { Meeting } from '../types/stage1'
import MeetingDialog from '../components/MeetingDialog.vue'
import { localMinute, meetingModelLabel, meetingTime } from '../utils/meetingForm'
import { ask } from '../utils/decisions'
import { useDraftGuard } from '../utils/draftGuard'

const route = useRoute(), router = useRouter()
const meetings = ref<Meeting[]>([]), query = ref(''), loading = ref(true), listError = ref('')
const creating = ref(false), editing = ref<Meeting>(), busy = ref(false)
const dialog = ref<InstanceType<typeof MeetingDialog>>()
const projects = ref<ProjectOut[]>([]), projectId = ref<number>(), candidates = ref(false)
let sequence = 0, debounce: number

async function refresh(withProjects = false) {
  const turn = ++sequence
  loading.value = true
  try {
    if (withProjects) {
      const rows = await listProjects()
      if (turn !== sequence) return
      projects.value = rows
      if (projectId.value && !rows.some(row => row.id === projectId.value)) projectId.value = undefined
    }
    const result = await listMeetings(query.value.trim(), projectId.value, projectId.value ? candidates.value : undefined)
    if (turn === sequence) {
      meetings.value = result
      listError.value = ''
    }
  } catch (cause) {
    if (turn === sequence) listError.value = errorText(cause)
  } finally {
    if (turn === sequence) loading.value = false
  }
}
watch([query, projectId, candidates], () => {
  ++sequence
  loading.value = true
  window.clearTimeout(debounce)
  debounce = window.setTimeout(() => refresh(), 220)
})
onMounted(() => {
  void refresh(true)
  if (route.query.create === '1') {
    openCreate()
    void router.replace({ name: 'meetings' })
  }
})
onBeforeUnmount(() => {
  ++sequence
  window.clearTimeout(debounce)
})
function openCreate() {
  editing.value = undefined
  creating.value = true
}
function closeDialog() {
  creating.value = false
  editing.value = undefined
}
function reviewed(meeting: Meeting) {
  editing.value = meeting
  meetings.value = meetings.value.map(row => row.id === meeting.id ? meeting : row)
}
async function saved(meeting: Meeting, next: 'close' | 'open' | 'generate', taskId?: number) {
  closeDialog()
  if (next === 'close') await refresh()
  else await router.push({ name: 'workbench', params: { id: meeting.id }, query: taskId ? { task: String(taskId) } : {} })
}
useDraftGuard(computed(() => Boolean((creating.value || editing.value) && dialog.value?.dirty)),
  computed(() => Boolean(dialog.value?.busy)), () => dialog.value?.save() ?? Promise.resolve(true))
async function remove(meeting: Meeting) {
  if (await ask({ title: '删除会议？', message: '「' + (meeting.title || '未命名会议') + '」将从会议列表移除。' + (meeting.projects.length ? '删除后将撤回本场会议对关联项目的任务和结论所作的更改。项目保留，其他会议和项目内的修改继续生效。' : ''), accept: '确认删除', danger: true }) !== 'accept') return
  busy.value = true
  try {
    await deleteMeeting(meeting.id)
    await refresh(true)
  } catch (cause) {
    listError.value = errorText(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="meeting-index">
    <div class="page-heading">
      <div><h1>会议纪要</h1><p>从会议原文整理结论、议题与行动项。</p></div>
      <button class="primary" :disabled="busy" @click="openCreate"><b aria-hidden="true">＋</b> 新建会议</button>
    </div>
    <div class="list-toolbar">
      <h2>会议列表 <span v-if="!loading && !listError" class="count">{{ meetings.length }}</span></h2>
      <div class="toolbar-actions meeting-filters"><label class="project-filter">筛选项目<AppSelect v-model="projectId" label="筛选项目" :options="[{ value: undefined, label: '全部项目' }, ...namedOptions(projects)]" /></label>
        <label v-if="projectId" class="check"><input v-model="candidates" type="checkbox" />包含待确认关联</label>
      <label class="search"><svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/></svg><input v-model="query" type="search" aria-label="按会议标题搜索" placeholder="按会议标题搜索" /></label></div>
    </div>
    <div v-if="listError" class="notice error" role="alert">{{ listError }} <button @click="refresh(true)">重试</button></div>
    <div v-else-if="loading" class="paper empty" role="status">正在读取会议…</div>
    <div v-else-if="!meetings.length" class="paper empty">
      <div class="document-symbol" aria-hidden="true"><i></i><i></i><i></i></div>
      <h2>{{ query || projectId ? '没有匹配的会议' : '还没有会议' }}</h2>
      <p>{{ query || projectId ? '试试其他关键词或项目筛选条件。' : '新建会议，粘贴逐字稿、上传文字文件或录音即可开始。' }}</p>
      <button v-if="query" @click="query = ''">清除搜索</button>
      <button v-else @click="openCreate">新建会议</button>
    </div>
    <div v-else class="meeting-grid">
      <article v-for="meeting in meetings" :key="meeting.id" class="paper meeting-card">
        <div class="section-head"><span class="meta">{{ meetingTime(meeting) }}</span>
          <span class="tag">{{ meetingModelLabel(meeting.model_name) || '尚无模型记录' }}</span></div>
        <h3><RouterLink :to="'/meetings/' + meeting.id">{{ meeting.title || '未命名会议' }}</RouterLink></h3>
        <p class="meta">参会人 · {{ meeting.participants.join('、') || '未提及' }}</p>
        <p class="meta">最后修改时间 · {{ localMinute(meeting.updated_at) }}</p>
        <div class="badges"><RouterLink v-for="p in meeting.projects" :key="p.id" class="tag" :to="'/projects/' + p.id">{{ p.name }} · {{ p.relation_source === 'candidate' ? '待确认' : '已关联' }}</RouterLink>
          <RouterLink v-if="meeting.latest_speech_job_status && meeting.latest_speech_job_status !== 'confirmed'" class="tag amber" :to="{ path: '/meetings/' + meeting.id, query: { tab: 'audio' } }">{{ speechLabels[meeting.latest_speech_job_status] }}</RouterLink></div>
        <div class="card-actions"><RouterLink class="button" :to="'/meetings/' + meeting.id">打开会议</RouterLink>
          <button :disabled="busy" @click="editing = meeting">编辑主题</button>
          <button class="quiet delete" :disabled="busy" @click="remove(meeting)">删除</button></div>
      </article>
    </div>
    <MeetingDialog v-if="creating || editing" ref="dialog" :meeting="editing" @close="closeDialog" @saved="saved" @reviewed="reviewed" />
  </section>
</template>
