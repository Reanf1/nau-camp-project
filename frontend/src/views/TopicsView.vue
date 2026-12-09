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
const open = ref(false),
  editing = ref<TopicOut>(),
  title = ref(''),
  description = ref(''),
  busy = ref(false),
  issue = ref('')
const dirty = computed(
  () =>
    open.value &&
    (title.value !== (editing.value?.title ?? '') || description.value !== (editing.value?.description ?? ''))
)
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
  if (!title.value.trim()) {
    issue.value = '请填写主题名称。'
    return false
  }
  busy.value = true
  issue.value = ''
  try {
    const body = { title: title.value.trim(), description: description.value.trim() }
    const t = editing.value ? await editTopic(editing.value.id, body) : await createTopic(body)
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
  <header class="page-heading">
    <div>
      <h1>决策分析</h1>
      <p>围绕一个决策主题汇集材料，核对事实与分歧。</p>
    </div>
    <button class="primary" :disabled="busy" @click="edit()">＋ 新建决策主题</button>
  </header>
  <p v-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重新读取</button></p>
  <p v-if="loading" class="paper empty">正在读取主题…</p>
  <div v-else-if="topics.length" class="meeting-grid">
    <article v-for="t in topics" :key="t.id" class="paper meeting-card">
      <span class="tag">{{ t.active_material_count }} / 5 份有效材料</span>
      <h2>
        <RouterLink :to="'/topics/' + t.id">{{ t.title }}</RouterLink>
      </h2>
      <p v-if="t.description" class="read-content">{{ t.description }}</p>
      <p class="meta">
        最近分析 · {{ t.latest_analysis_at ? localMinute(t.latest_analysis_at) : '尚无分析记录' }}
      </p>
      <div class="card-actions">
        <RouterLink class="button" :to="'/topics/' + t.id">打开工作台</RouterLink
        ><button :disabled="busy" @click="edit(t)">编辑主题</button
        ><button class="quiet delete" :disabled="busy" @click="remove(t)">删除主题</button>
      </div>
    </article>
  </div>
  <div v-else-if="!error" class="paper empty">
    <h2>还没有决策主题</h2>
    <p>创建主题后，可添加会议纪要和其他材料。</p>
  </div>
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
