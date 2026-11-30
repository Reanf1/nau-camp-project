<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElDropdown, ElDropdownMenu, ElDropdownItem } from 'element-plus'
import 'element-plus/es/components/dropdown/style/css'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, errorText } from '../api/client'
import {
  exportMinutes, generateMinutes, getLatestDocument, getMeeting, getMinutes, patchMinutes, replaceDocument,
} from '../api/stage1'
import type { Document, ExportFormat, Meeting, Minutes, Ref as Source } from '../types/stage1'
import AppDialog from '../components/AppDialog.vue'
import AuditDrawer from '../components/AuditDrawer.vue'
import MinutesEditor from '../components/MinutesEditor.vue'
import TranscriptInput from '../components/TranscriptInput.vue'
import TranscriptPane from '../components/TranscriptPane.vue'
import { ask, askDraft } from '../utils/decisions'
import { useDraftGuard } from '../utils/draftGuard'
import { buildPatch, draftFrom, type MinutesDraft } from '../utils/minutesDraft'
import { limitsKey, newTranscript, validatedSource } from '../utils/transcript'

const route = useRoute(), router = useRouter(), id = Number(route.params.id)
const limits = inject(limitsKey)
const meeting = ref<Meeting>(), latest = ref<Document>(), minutes = ref<Minutes | null>(null), draft = ref<MinutesDraft>()
const pane = ref<InstanceType<typeof TranscriptPane>>(), target = ref<number | 'summary' | null>(null)
const loading = ref(true), operation = ref(''), exporting = ref(false), audit = ref(false)
const error = ref(''), message = ref(''), errorCode = ref(0)
const docEditor = ref(false), docSource = ref(newTranscript()), docError = ref(''), requireConfirm = ref(false)
let alive = true
onBeforeUnmount(() => { alive = false })

const busy = computed(() => !!operation.value)
function hasSavedCopy(value: Minutes | null) {
  return value && (value.status === 'saved' || (value.document_id !== null && value.revision_no > 0))
}
const saved = computed(() => Boolean(hasSavedCopy(minutes.value)))
const patch = computed(() => minutes.value && draft.value ? buildPatch(minutes.value, draft.value) : null)
const dirty = computed(() => Boolean(patch.value && Object.keys(patch.value).length > 1))
const docDirty = computed(() => docEditor.value && (docSource.value.mode === 'file'
  ? Boolean(docSource.value.file) : docSource.value.text !== latest.value?.raw_text))
const hasDraft = computed(() => dirty.value || docDirty.value)
const formats: { id: ExportFormat; label: string }[] = [
  { id: 'docx', label: 'Word (.docx)' }, { id: 'xlsx', label: 'Excel (.xlsx)' }, { id: 'md', label: 'Markdown (.md)' },
]

function feedback(cause: unknown) {
  errorCode.value = cause instanceof ApiError ? cause.code : 0
  error.value = errorText(cause)
  message.value = ''
}
function clearFeedback() { error.value = ''; errorCode.value = 0; message.value = '' }
function acceptMinutes(value: Minutes | null) {
  minutes.value = value
  draft.value = value && hasSavedCopy(value) ? draftFrom(value) : undefined
  target.value = null
}
async function fetchMinutes() {
  try { return await getMinutes(id) }
  catch (cause) {
    if (cause instanceof ApiError && cause.httpStatus === 404 && cause.code === 40401) return null
    throw cause
  }
}
async function load() {
  loading.value = true
  clearFeedback()
  try {
    // 三份数据全部成功才替换快照；刷新失败不清除原来的编辑内容。
    const [info, doc, copy] = await Promise.all([getMeeting(id), getLatestDocument(id), fetchMinutes()])
    meeting.value = info; latest.value = doc
    acceptMinutes(copy)
    return true
  } catch (cause) { feedback(cause); return false }
  finally { loading.value = false }
}
onMounted(async () => {
  const autogenerate = route.query.generate === '1'
  if (autogenerate) await router.replace({ name: 'workbench', params: { id } })
  if (await load() && alive && autogenerate) await generate('ensure')
})

async function save() {
  if (!dirty.value) return true
  if (busy.value || !minutes.value || !draft.value || !patch.value) return false
  if (draft.value.rows.some(row => !row.content.trim())) {
    feedback(new ApiError(422, 42210, '条目内容不能为空，请补充后保存'))
    return false
  }
  operation.value = 'save'; clearFeedback()
  try {
    acceptMinutes(await patchMinutes(minutes.value.id, patch.value))
    message.value = '修改已保存'
    return true
  } catch (cause) { feedback(cause); return false }
  finally { operation.value = '' }
}
async function reload() {
  if (busy.value || loading.value) return
  if (hasDraft.value && await ask({ title: '重新载入已保存版本？', message: '载入成功后，将放弃本页草稿并显示服务器版本。', accept: '放弃草稿并重新载入', danger: true }) !== 'accept') return
  if (await load()) docEditor.value = false
}
async function generate(mode: 'ensure' | 'regenerate') {
  if (busy.value || loading.value) return
  if (mode === 'regenerate' && await ask({
    title: '重新生成纪要？', message: '将基于最新原文生成，成功后会覆盖已保存纪要和当前编辑。', accept: '确认重新生成', danger: true,
  }) !== 'accept') return
  if (mode === 'ensure' && dirty.value) return
  operation.value = 'generate'; clearFeedback(); target.value = null
  try {
    const result = await generateMinutes(id, mode, mode === 'regenerate')
    if (!alive) return
    acceptMinutes(result)
    message.value = mode === 'ensure' ? '纪要已就绪' : '已根据最新原文重新生成'
    // 另一窗口可能已更换原文；此处读取失败也不能让用户误以为生成失败。
    try { latest.value = await getLatestDocument(id) }
    catch (cause) { error.value = '纪要已保存，最新原文读取失败。' + errorText(cause) }
  } catch (cause) { feedback(cause) }
  finally { operation.value = '' }
}

function editDocument() {
  if (!latest.value) return
  docSource.value = newTranscript(latest.value.raw_text)
  docError.value = ''; requireConfirm.value = false; docEditor.value = true
}
async function saveDocument() {
  if (busy.value || !latest.value) return false
  if (!docDirty.value) { docEditor.value = false; return true }
  docError.value = ''
  try {
    const source = validatedSource(docSource.value, limits?.value?.t1_max_chars)
    const confirm = saved.value || requireConfirm.value
    if (confirm && await ask({ title: '保存新版原文？', message: '现有纪要继续引用历史原文，需重新生成才能更新。', accept: '确认保存新版' }) !== 'accept') return false
    operation.value = 'document'
    latest.value = await replaceDocument(id, source, confirm)
    docEditor.value = false; target.value = null; clearFeedback()
    // 保留正在编辑的纪要及其原版本号，由 PATCH 继续执行并发校验。
    if (minutes.value && saved.value) minutes.value.needs_regenerate = true
    message.value = '新版原文已保存'
    if (!dirty.value) {
      try { acceptMinutes(await fetchMinutes()) }
      catch (cause) { error.value = '原文已保存，纪要状态读取失败。' + errorText(cause) }
    }
    return true
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === 40908) requireConfirm.value = true
    if (docEditor.value) docError.value = errorText(cause)
    else feedback(cause)
    return false
  } finally { operation.value = '' }
}
async function closeDocument() {
  if (busy.value) return
  if (docDirty.value) {
    const choice = await askDraft()
    if (choice === 'cancel') return
    if (choice === 'accept') { await saveDocument(); return }
  }
  docEditor.value = false
}
useDraftGuard(hasDraft, computed(() => busy.value || loading.value && !!meeting.value), async () => {
  if (docDirty.value && !(await saveDocument())) return false
  return save()
})

let selection = 0
async function bind(key: number | 'summary') {
  const turn = ++selection
  target.value = null
  if (await pane.value?.startPicking() && turn === selection && !busy.value) target.value = key
}
function show(source: Source) {
  ++selection; target.value = null
  void pane.value?.display(source.document_id, source)
}
function pick(source: Source) {
  if (!draft.value || target.value === null || source.document_id !== minutes.value?.document_id) return
  const refs = target.value === 'summary' ? draft.value.summary_source_refs : draft.value.rows.find(row => row.id === target.value)?.source_refs
  if (!refs) { target.value = null; return }
  const index = refs.findIndex(old => old.document_id === source.document_id && old.char_start === source.char_start && old.char_end === source.char_end)
  if (index < 0) refs.push(source)
  else refs[index] = source
  show(source)
}
async function exportFile(format: ExportFormat) {
  if (!saved.value || !minutes.value || exporting.value) return
  if (dirty.value) {
    const choice = await askDraft(true)
    if (choice === 'cancel' || (choice === 'accept' && !(await save()))) return
  }
  exporting.value = true
  try {
    const blob = await exportMinutes(minutes.value.id, format)
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob); link.download = 'minutes-' + minutes.value.id + '.' + format
    document.body.append(link); link.click(); link.remove()
    window.setTimeout(() => URL.revokeObjectURL(link.href), 10_000)
    message.value = '已导出 ' + format.toUpperCase() + ' 文件'
  } catch (cause) { feedback(cause) }
  finally { exporting.value = false }
}
</script>

<template>
  <RouterLink class="back-link" to="/meetings">返回会议列表</RouterLink>
  <p v-if="loading" class="paper empty" role="status">正在载入会议工作台…</p>
  <div v-if="error" class="notice error" role="alert">{{ error }}
    <button v-if="!meeting || errorCode === 40901 || errorCode === 40902 || errorCode === 0" :disabled="busy || loading" @click="reload">
      {{ errorCode === 40901 ? '重新载入已保存版本' : '重新载入' }}</button>
    <button v-else-if="errorCode === 40908" :disabled="busy" @click="generate('regenerate')">确认覆盖…</button>
  </div>
  <template v-if="meeting && latest && !loading">
    <div class="work-heading">
      <div><h1>{{ meeting.title || '未命名会议' }}</h1>
        <p class="meta">会议日期 · {{ meeting.meeting_date || '未提及' }}　 参会人 · {{ meeting.participants.join('、') || '未提及' }}</p></div>
      <div class="badges"><span class="tag">{{ minutes?.model_name || meeting.model_name || '尚无模型记录' }}</span>
        <span class="tag">纪要版本 {{ minutes?.revision_no ?? 0 }}</span></div>
    </div>
    <div class="work-toolbar">
      <span class="draft-status" :class="{ changed: dirty }"><i></i>{{ dirty ? '有未保存修改' : saved ? '已保存' : '尚无已保存纪要' }}</span>
      <div class="toolbar-actions">
        <button :class="{ primary: !saved }" :disabled="busy || dirty" @click="generate('ensure')">{{ operation === 'generate' ? '生成中…' : '生成纪要' }}</button>
        <button :disabled="busy || !saved" @click="generate('regenerate')">重新生成</button>
        <button class="primary" :disabled="busy || !dirty" @click="save">{{ operation === 'save' ? '保存中…' : '保存修改' }}</button>
        <el-dropdown trigger="click" :disabled="!saved || exporting || (busy && dirty)" @command="exportFile">
          <button :disabled="!saved || exporting || (busy && dirty)">{{ exporting ? '导出中…' : '导出 ▾' }}</button>
          <template #dropdown><el-dropdown-menu>
            <el-dropdown-item v-for="format in formats" :key="format.id" :command="format.id">{{ format.label }}</el-dropdown-item>
          </el-dropdown-menu></template>
        </el-dropdown>
        <button @click="audit = true">修改记录</button>
      </div>
    </div>
    <p v-if="minutes?.needs_regenerate" class="notice amber">原文已改，待重新生成。当前纪要的出处仍指向生成时的原文。</p>
    <p v-if="minutes?.last_generation_error && !error" class="notice error">{{ minutes.last_generation_error }}</p>
    <p v-if="message" class="notice success" role="status">{{ message }}</p>
    <div class="work-grid">
      <MinutesEditor v-if="draft" v-model="draft" :busy="busy" :can-bind="!!minutes?.document_id" @show="show" @bind="bind" />
      <section v-else class="paper empty">
        <div class="document-symbol" aria-hidden="true"><i></i><i></i><i></i></div>
        <h2>{{ operation === 'generate' || minutes?.status === 'generating' ? '正在生成纪要' : '尚无已保存纪要' }}</h2>
        <p>生成后可在此核对摘要、结论、议题和行动项。</p>
      </section>
      <TranscriptPane ref="pane" :latest="latest" :bound-id="minutes?.document_id ?? null" :picking="target !== null" :busy="busy"
        @edit="editDocument" @pick="pick" @cancel="target = null" />
    </div>
  </template>
  <AppDialog v-if="docEditor" title="编辑会议原文" @cancel="closeDocument">
    <fieldset :disabled="busy"><TranscriptInput v-model="docSource" /></fieldset>
    <p v-if="docError" class="notice error" role="alert">{{ docError }}</p>
    <div class="dialog-actions"><button :disabled="busy" @click="closeDocument">取消</button>
      <button class="primary" :disabled="busy || docSource.reading || !docDirty" @click="saveDocument">保存新版原文</button></div>
  </AppDialog>
  <AuditDrawer v-if="audit" :meeting-id="id" @close="audit = false" />
</template>
