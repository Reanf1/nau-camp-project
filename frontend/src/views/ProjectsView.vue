<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { listProjects } from '../api/stage2'
import { errorText } from '../api/client'
import type { ProjectOut } from '../types/stage2'
import { localMinute } from '../utils/meetingForm'
import { confirmDeleteProject } from '../utils/deleteProject'
import { useDraftGuard } from '../utils/draftGuard'
import ProjectEditDialog from '../components/ProjectEditDialog.vue'
const projects = ref<ProjectOut[]>([]), loading = ref(true), error = ref(''), query = ref('')
const editing = ref<ProjectOut>(), dialog = ref(false), removing = ref(false)
const form = ref<InstanceType<typeof ProjectEditDialog>>()
const mayClose = useDraftGuard(computed(() => !!form.value?.dirty), computed(() => !!form.value?.busy),
  () => form.value?.save() ?? Promise.resolve(true))
async function closeEditor() { if (await mayClose()) dialog.value = false }
const results = computed(() => projects.value.filter(p => (p.name + ' ' + p.description).toLowerCase().includes(query.value.trim().toLowerCase())))
async function load() {
  loading.value = true
  error.value = ''
  try {
    projects.value = await listProjects() } catch (cause) { error.value = errorText(cause) } finally { loading.value = false
  }
}
onMounted(load)
function open(project?: ProjectOut) {
  editing.value = project
  dialog.value = true
}
async function saved() {
  dialog.value = false
  await load()
}
async function remove(project: ProjectOut) {
  removing.value = true
  try {
    if (await confirmDeleteProject(project)) await load() } catch (cause) { error.value = errorText(cause) } finally { removing.value = false
  }
}
</script>
<template>
  <section>
    <div class="page-heading"><div><h1>项目跟进</h1><p>查看项目结论、任务进展及相关会议。</p></div>
      <button class="primary" @click="open()">＋ 新建项目</button></div>
    <div class="list-toolbar"><h2>项目列表 <span class="count">{{ results.length }}</span></h2>
      <label class="search"><svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/></svg><input v-model="query" type="search" aria-label="搜索项目" placeholder="搜索项目名称或说明" /></label></div>
    <p v-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重新读取项目</button></p>
    <p v-if="loading" class="paper empty" role="status">正在读取项目…</p>
    <div v-else-if="results.length" class="meeting-grid"><article v-for="p in results" :key="p.id" class="paper meeting-card">
      <div class="meta work-meta"><span>创建时间 · {{ localMinute(p.created_at) }}</span><span>最后修改时间 · {{ localMinute(p.updated_at) }}</span></div>
      <h3><RouterLink :to="'/projects/' + p.id">{{ p.name }}</RouterLink></h3><p class="read-content">{{ p.description }}</p>
      <div class="card-actions"><RouterLink class="button" :to="'/projects/' + p.id">打开项目</RouterLink>
        <button @click="open(p)">编辑项目</button><button class="quiet delete" :disabled="removing" @click="remove(p)">删除</button></div>
    </article></div>
    <div v-else-if="!error" class="paper empty"><h2>{{ query ? '没有匹配的项目' : '还没有项目' }}</h2>
      <p>{{ query ? '试试其他关键词。' : '可直接新建项目，也可在会议纪要中按事项确认归属时创建。' }}</p></div>
    <ProjectEditDialog v-if="dialog" ref="form" :project="editing" :projects="projects" @close="closeEditor" @saved="saved" />
  </section>
</template>
