<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { createMeeting, deleteMeeting, listMeetings } from '../api/stage1'
import { errorText } from '../api/client'
import type { Meeting } from '../types/stage1'
import AppDialog from '../components/AppDialog.vue'
import TranscriptInput from '../components/TranscriptInput.vue'
import { ask, askDraft } from '../utils/decisions'
import { useDraftGuard } from '../utils/draftGuard'
import { limitsKey, newTranscript, validatedSource } from '../utils/transcript'

const route = useRoute(), router = useRouter()
const limits = inject(limitsKey)
const meetings = ref<Meeting[]>([]), query = ref(''), loading = ref(true), listError = ref('')
const creating = ref(false), busy = ref(false), formError = ref('')
const title = ref(''), date = ref(''), participants = ref(''), source = ref(newTranscript())
const dirty = computed(() => creating.value && Boolean(title.value || date.value || participants.value || source.value.text || source.value.file))
let sequence = 0, debounce: number

async function refresh() {
  const turn = ++sequence
  loading.value = true
  try {
    const result = await listMeetings(query.value.trim())
    if (turn === sequence) { meetings.value = result; listError.value = '' }
  } catch (cause) { if (turn === sequence) listError.value = errorText(cause) }
  finally { if (turn === sequence) loading.value = false }
}
watch(query, () => {
  ++sequence
  loading.value = true
  window.clearTimeout(debounce)
  debounce = window.setTimeout(refresh, 220)
})
onMounted(() => {
  void refresh()
  if (route.query.create === '1') {
    openCreate()
    void router.replace({ name: 'meetings' })
  }
})
onBeforeUnmount(() => { ++sequence; window.clearTimeout(debounce) })
function openCreate() {
  title.value = ''; date.value = ''; participants.value = ''; source.value = newTranscript()
  formError.value = ''; creating.value = true
}

async function submit(open: boolean, generate = false) {
  if (busy.value) return false
  busy.value = true
  formError.value = ''
  let result: Meeting
  try {
    const names = participants.value.split(/[、,，;；\n]/).map(name => name.trim()).filter(Boolean)
    result = await createMeeting(validatedSource(source.value, limits?.value?.t1_max_chars), {
      title: title.value.trim() || undefined, meeting_date: date.value || undefined, participants: names.length ? names : undefined,
    })
    creating.value = false
  } catch (cause) { formError.value = errorText(cause); return false }
  finally { busy.value = false }
  if (open) await router.push({ name: 'workbench', params: { id: result.id }, query: generate ? { generate: '1' } : {} })
  else await refresh()
  return true
}
useDraftGuard(dirty, busy, () => submit(false))
async function closeCreate() {
  if (busy.value) return
  if (dirty.value) {
    const choice = await askDraft()
    if (choice === 'cancel') return
    if (choice === 'accept') { await submit(false); return }
  }
  creating.value = false
}
async function remove(meeting: Meeting) {
  if (await ask({ title: '删除会议？', message: '「' + (meeting.title || '未命名会议') + '」将从会议列表移除。', accept: '确认删除', danger: true }) !== 'accept') return
  busy.value = true
  try { await deleteMeeting(meeting.id); await refresh() }
  catch (cause) { listError.value = errorText(cause) }
  finally { busy.value = false }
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
      <label class="search"><span aria-hidden="true">⌕</span><input v-model="query" type="search" aria-label="按会议标题搜索" placeholder="按会议标题搜索" /></label>
    </div>
    <div v-if="listError" class="notice error" role="alert">{{ listError }} <button @click="refresh">重试</button></div>
    <div v-else-if="loading" class="paper empty" role="status">正在读取会议…</div>
    <div v-else-if="!meetings.length" class="paper empty">
      <div class="document-symbol" aria-hidden="true"><i></i><i></i><i></i></div>
      <h2>{{ query ? '没有匹配的会议' : '还没有会议' }}</h2>
      <p>{{ query ? '试试其他标题关键词。' : '新建会议，粘贴原文或上传 .txt 文件即可开始。' }}</p>
      <button v-if="query" @click="query = ''">清除搜索</button>
      <button v-else @click="openCreate">新建会议</button>
    </div>
    <div v-else class="meeting-grid">
      <article v-for="meeting in meetings" :key="meeting.id" class="paper meeting-card">
        <div class="section-head"><span class="meta">{{ meeting.meeting_date || '未提及' }}</span>
          <span class="tag">{{ meeting.model_name || '尚无模型记录' }}</span></div>
        <h3><RouterLink :to="'/meetings/' + meeting.id">{{ meeting.title || '未命名会议' }}</RouterLink></h3>
        <p class="meta">参会人 · {{ meeting.participants.join('、') || '未提及' }}</p>
        <div class="card-actions"><RouterLink class="button" :to="'/meetings/' + meeting.id">打开会议</RouterLink>
          <button class="quiet delete" :disabled="busy" @click="remove(meeting)">删除</button></div>
      </article>
    </div>
    <AppDialog v-if="creating" title="新建会议" @cancel="closeCreate">
      <fieldset :disabled="busy">
        <label>会议主题 <small>选填</small><input v-model="title" placeholder="未命名会议" /></label>
        <div class="field-grid"><label>会议日期 <small>选填</small><input v-model="date" type="date" /></label>
          <label>参会人 <small>选填</small><input v-model="participants" placeholder="多位姓名用顿号或逗号分隔" /></label></div>
        <TranscriptInput v-model="source" />
      </fieldset>
      <p v-if="formError" role="alert" class="notice error">{{ formError }}</p>
      <div class="dialog-actions"><button :disabled="busy" @click="closeCreate">取消</button>
        <button :disabled="busy || source.reading" @click="submit(true)">仅创建会议</button>
        <button class="primary" :disabled="busy || source.reading" @click="submit(true, true)">{{ busy ? '正在创建…' : '创建并生成纪要' }}</button></div>
    </AppDialog>
  </section>
</template>
