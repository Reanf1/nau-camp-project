<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { createTopic, deleteTopic, editTopic, listTopics } from '../api/stage3'
import type { TopicOut } from '../types/stage3'
import { topicError } from '../utils/topic'
import { ask } from '../utils/decisions'
import { localMinute } from '../utils/meetingForm'
import { useDraftGuard } from '../utils/draftGuard'
import AppDialog from '../components/AppDialog.vue'
const topics = ref<TopicOut[]>([]),
  loading = ref(true),
  error = ref('')
const query = ref('')
const results = computed(() => {
  const term = query.value.trim().toLowerCase()
  return topics.value.filter(({ title, description }) =>
    title.toLowerCase().includes(term) || description.toLowerCase().includes(term)
  )
})
const open = ref(false),
  editing = ref<TopicOut>(),
  title = ref(''),
  description = ref(''),
  busy = ref(false),
  issue = ref('')
const changes = computed(() => ({
  ...(title.value.trim() !== (editing.value?.title ?? '').trim() && { title: title.value.trim() }),
  ...(description.value.trim() !== (editing.value?.description ?? '').trim() && { description: description.value.trim() })
}))
const dirty = computed(() => open.value && Object.keys(changes.value).length > 0)
const mayClose = useDraftGuard(dirty, busy, save)
async function load() {
  loading.value = true
  error.value = ''
  try {
    topics.value = await listTopics()
  } catch (e) {
    error.value = topicError(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)
function edit(t?: TopicOut) {
  editing.value = t
  title.value = t?.title ?? ''
  description.value = t?.description ?? ''
  issue.value = ''
  open.value = true
}
async function close() {
  if (!busy.value && (await mayClose())) open.value = false
}
async function save() {
  if (busy.value) return false
  if (editing.value && !dirty.value) {
    open.value = false
    return true
  }
  if (!title.value.trim()) {
    issue.value = '请填写主题名称。'
    return false
  }
  busy.value = true
  issue.value = ''
  try {
    const body = { title: title.value.trim(), description: description.value.trim() }
    const t = editing.value ? await editTopic(editing.value.id, changes.value) : await createTopic(body)
    topics.value = [t, ...topics.value.filter((row) => row.id !== t.id)].sort((a, b) => b.id - a.id)
    open.value = false
    return true
  } catch (e) {
    issue.value = topicError(e)
    return false
  } finally {
    busy.value = false
  }
}
async function remove(t: TopicOut) {
  if (
    (await ask({
      title: '删除「' + t.title + '」？',
      message: '删除后将无法从主题列表查看本主题及其分析记录。',
      accept: '删除主题',
      danger: true
    })) !== 'accept'
  )
    return
  busy.value = true
  error.value = ''
  try {
    await deleteTopic(t.id)
    topics.value = topics.value.filter((x) => x.id !== t.id)
  } catch (e) {
    error.value = topicError(e)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <section>
    <header class="page-heading">
      <div>
        <h1>决策分析</h1>
        <p>围绕一个决策主题汇集材料，核对事实与分歧。</p>
      </div>
      <button class="primary" :disabled="busy" @click="edit()">＋ 新建决策主题</button>
    </header>
    <div class="list-toolbar">
      <h2>主题列表 <span class="count">{{ results.length }}</span></h2>
      <label class="search">
        <svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/>
        </svg>
        <input v-model="query" type="search" aria-label="搜索决策主题" placeholder="搜索主题名称或简介" />
      </label>
    </div>
    <p v-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重新读取</button></p>
    <p v-if="loading" class="paper empty" role="status">正在读取主题…</p>
    <div v-else-if="results.length" class="meeting-grid">
      <article v-for="t in results" :key="t.id" class="paper meeting-card">
        <div class="section-head">
          <span class="tag">{{ t.active_material_count }} / 5 份有效材料</span>
        </div>
        <h3><RouterLink :to="'/topics/' + t.id">{{ t.title }}</RouterLink></h3>
        <p v-if="t.description" class="read-content">{{ t.description }}</p>
        <p class="meta">最近分析 · {{ t.latest_analysis_at ? localMinute(t.latest_analysis_at) : '尚无分析记录' }}</p>
        <div class="card-actions">
          <RouterLink class="button" :to="'/topics/' + t.id">打开主题</RouterLink>
          <button :disabled="busy" @click="edit(t)">编辑主题</button>
          <button class="quiet delete" :disabled="busy" @click="remove(t)">删除</button>
        </div>
      </article>
    </div>
    <div v-else-if="!error" class="paper empty">
      <h2>{{ query.trim() ? '没有匹配的决策主题' : '还没有决策主题' }}</h2>
      <p>{{ query.trim() ? '试试其他关键词。' : '创建主题后，可添加会议纪要和其他材料。' }}</p>
    </div>
  </section>
  <AppDialog
    v-if="open"
    compact
    :title="editing ? '编辑主题' : '新建决策主题'"
    :close-disabled="busy"
    @cancel="close"
  >
    <fieldset :disabled="busy">
      <label>主题名称<input v-model="title" maxlength="255" required /></label
      ><label>简介<textarea v-model="description" rows="3" /></label>
    </fieldset>
    <template #feedback
      ><p v-if="issue" class="dialog-feedback notice error" role="alert">{{ issue }}</p></template
    >
    <template #actions
      ><button :disabled="busy" @click="close">取消</button
      ><button class="primary" :disabled="busy" @click="save">保存主题</button></template
    >
  </AppDialog>
</template>
