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
import MeetingDialog from '../components/MeetingDialog.vue'
import { meetingTime } from '../utils/meetingForm'
import MinutesEditor from '../components/MinutesEditor.vue'
import TranscriptInput from '../components/TranscriptInput.vue'
import TranscriptPane from '../components/TranscriptPane.vue'
import { ask, askDraft } from '../utils/decisions'
import { useDraftGuard } from '../utils/draftGuard'
import { buildSubmission, draftFrom, emptyMessage, firstEmpty, serverTarget, type ActiveSource, type MinutesDraft, type Target } from '../utils/minutesDraft'
import { limitsKey, newTranscript, validatedSource } from '../utils/transcript'

const route = useRoute(), router = useRouter(), id = Number(route.params.id)
const limits = inject(limitsKey)
const meeting = ref<Meeting>(), latest = ref<Document>(), minutes = ref<Minutes | null>(null), draft = ref<MinutesDraft>()
const pane = ref<InstanceType<typeof TranscriptPane>>(), target = ref<number | 'summary' | null>(null)
const editor = ref<InstanceType<typeof MinutesEditor>>(), invalid = ref<Target>()
const active = ref<ActiveSource | null>(null), editInfo = ref(false), infoDialog = ref<InstanceType<typeof MeetingDialog>>()
let selection = 0, pendingKey: Target | null = null
const loading = ref(true), operation = ref(''), exporting = ref(false), audit = ref(false)
const error = ref(''), message = ref(''), errorCode = ref(0)
const docInput = ref<InstanceType<typeof TranscriptInput>>()
const docEditor = ref(false), docSource = ref(newTranscript()), docError = ref(''), requireConfirm = ref(false)
let alive = true
onBeforeUnmount(() => { alive = false })

const busy = computed(() => !!operation.value)
function hasSavedCopy(value: Minutes | null) {
  return value && (value.status === 'saved' || (value.document_id !== null && value.revision_no > 0))
}
const saved = computed(() => Boolean(hasSavedCopy(minutes.value)))
const submission = computed(() => minutes.value && draft.value ? buildSubmission(minutes.value, draft.value) : null)
const dirty = computed(() => Boolean(submission.value && Object.keys(submission.value.patch).length > 1))
const docDirty = computed(() => docEditor.value && (docSource.value.mode === 'file'
  ? Boolean(docSource.value.file) : docSource.value.text !== latest.value?.raw_text))
const hasDraft = computed(() => dirty.value || docDirty.value || (editInfo.value && !!infoDialog.value?.dirty))
const formats: { id: ExportFormat; label: string }[] = [
  { id: 'docx', label: 'Word (.docx)' }, { id: 'xlsx', label: 'Excel (.xlsx)' }, { id: 'md', label: 'Markdown (.md)' },
]

function feedback(cause: unknown) {
  invalid.value = undefined
  errorCode.value = cause instanceof ApiError ? cause.code : 0
  error.value = errorText(cause)
  message.value = ''
}
function clearFeedback() { invalid.value = undefined; error.value = ''; errorCode.value = 0; message.value = '' }
function acceptMinutes(value: Minutes | null) {
  minutes.value = value
  draft.value = value && hasSavedCopy(value) ? draftFrom(value) : undefined
  invalid.value = undefined
  resetLink()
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

function flagEmpty(key: Target, cause?: ApiError) {
  if (!draft.value) return
  const detail = emptyMessage(draft.value, key)
  if (!detail && cause) { feedback(cause); return }
  invalid.value = key
  errorCode.value = 42210
  error.value = detail + (cause?.traceId ? ' · 排查编号 ' + cause.traceId : '')
  message.value = ''
  void editor.value?.locate(key)
}
function corrected(key: Target) {
  if (invalid.value === key) clearFeedback()
}
async function save() {
  if (!dirty.value) return true
  if (busy.value || !minutes.value || !draft.value || !submission.value) return false
  const missing = firstEmpty(draft.value)
  if (missing !== undefined) { flagEmpty(missing); return false }
  const { patch, itemKeys } = submission.value
  operation.value = 'save'; clearFeedback()
  try {
    acceptMinutes(await patchMinutes(minutes.value.id, patch))
    message.value = '修改已保存'
    return true
  } catch (cause) {
    operation.value = ''
    const key = cause instanceof ApiError && cause.code === 42210 ? serverTarget(cause.data, itemKeys) : undefined
    if (key !== undefined && cause instanceof ApiError) flagEmpty(key, cause)
    else feedback(cause)
    return false
  } finally { operation.value = '' }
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
    // 生成可能回填参会人，另一个窗口也可能更换原文，分别应用成功的回读结果。
    const [info, doc] = await Promise.allSettled([getMeeting(id), getLatestDocument(id)])
    const failures = []
    if (info.status === 'fulfilled') meeting.value = info.value
    else failures.push('会议信息读取失败。' + errorText(info.reason))
    if (doc.status === 'fulfilled') latest.value = doc.value
    else failures.push('最新原文读取失败。' + errorText(doc.reason))
    if (failures.length) error.value = '纪要已保存。' + failures.join(' ')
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
    if (docEditor.value) {
      docError.value = errorText(cause)
      if (cause instanceof ApiError && cause.code === 42210) void docInput.value?.focusInput()
    }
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
useDraftGuard(hasDraft, computed(() => busy.value || !!infoDialog.value?.busy || loading.value && !!meeting.value), async () => {
  if (editInfo.value && infoDialog.value?.dirty && !(await infoDialog.value.save())) return false
  if (docDirty.value && !(await saveDocument())) return false
  return save()
})

function resetLink(key?: Target) {
  if (key !== undefined && key !== target.value && key !== pendingKey && key !== active.value?.target) return
  ++selection; pendingKey = null; target.value = null; active.value = null
  pane.value?.clearHighlight()
}
async function bind(key: Target) {
  resetLink()
  const turn = selection
  pendingKey = key
  if (await pane.value?.startPicking() && turn === selection && !busy.value) target.value = key
}
async function show(link: ActiveSource) {
  resetLink()
  const turn = selection
  pendingKey = link.target
  if (await pane.value?.display(link.source.document_id, link.source) && turn === selection) active.value = link
}
function pick(source: Source) {
  const key = target.value
  if (!draft.value || key === null || source.document_id !== minutes.value?.document_id) return
  const refs = key === 'summary' ? draft.value.summary_source_refs : draft.value.rows.find(row => row.id === key)?.source_refs
  if (!refs) { resetLink(); return }
  let index = refs.findIndex(old => old.document_id === source.document_id && old.char_start === source.char_start && old.char_end === source.char_end)
  if (index < 0) index = refs.push(source) - 1
  else refs[index] = source
  void show({ target: key, index, source })
}
function meetingSaved(value: Meeting) {
  meeting.value = value
  editInfo.value = false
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
    <button v-if="invalid !== undefined" @click="editor?.locate(invalid)">定位到该项</button>
    <button v-else-if="!meeting || errorCode === 40901 || errorCode === 40902 || errorCode === 0" :disabled="busy || loading" @click="reload">
      {{ errorCode === 40901 ? '重新载入已保存版本' : '重新载入' }}</button>
    <button v-else-if="errorCode === 40908" :disabled="busy" @click="generate('regenerate')">确认覆盖…</button>
  </div>
  <template v-if="meeting && latest && !loading">
    <div class="work-heading">
      <div><h1>{{ meeting.title || '未命名会议' }}</h1>
        <p class="meta">会议时间 · {{ meetingTime(meeting) }}　 参会人 · {{ meeting.participants.join('、') || '未提及' }}</p></div>
      <div class="badges"><button :disabled="busy" @click="editInfo = true">编辑会议</button><span class="tag">{{ minutes?.model_name || meeting.model_name || '尚无模型记录' }}</span>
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
      <MinutesEditor v-if="draft" ref="editor" v-model="draft" :busy="busy" :can-bind="!!minutes?.document_id" :active="active" :invalid="invalid"
        @show="show" @bind="bind" @reset-link="resetLink" @invalid="flagEmpty" @corrected="corrected"
        @confirmed="message = '已移入正式区，请点击保存修改'" />
      <section v-else class="paper empty">
        <div class="document-symbol" aria-hidden="true"><i></i><i></i><i></i></div>
        <h2>{{ operation === 'generate' || minutes?.status === 'generating' ? '正在生成纪要' : '尚无已保存纪要' }}</h2>
        <p>生成后可在此核对摘要、结论、议题和行动项。</p>
      </section>
      <TranscriptPane ref="pane" :latest="latest" :bound-id="minutes?.document_id ?? null" :picking="target !== null" :busy="busy"
        @edit="editDocument" @pick="pick" @cancel="resetLink()" @change-version="resetLink()" />
    </div>
  </template>
  <MeetingDialog v-if="editInfo && meeting" ref="infoDialog" :meeting="meeting" @close="editInfo = false" @saved="meetingSaved" />
  <AppDialog v-if="docEditor" title="编辑会议原文" @cancel="closeDocument">
    <fieldset :disabled="busy"><TranscriptInput ref="docInput" v-model="docSource" /></fieldset>
    <p v-if="docError" class="notice error" role="alert">{{ docError }}</p>
    <div class="dialog-actions"><button :disabled="busy" @click="closeDocument">取消</button>
      <button class="primary" :disabled="busy || docSource.reading || !docDirty" @click="saveDocument">保存新版原文</button></div>
  </AppDialog>
  <AuditDrawer v-if="audit" :meeting-id="id" @close="audit = false" />
</template>
