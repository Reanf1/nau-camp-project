<script setup lang="ts">
import ProgressBar from '../components/ProgressBar.vue'
import { goBack, scrollToTop } from '../utils/navigation'
import { computed, nextTick, onBeforeUnmount, onMounted, provide, ref, watch } from 'vue'
import MeetingWorkbenchHeader from '../components/MeetingWorkbenchHeader.vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, errorText } from '../api/client'
import {
  dismissDateWarnings, exportMinutes, generateMinutes, getDocument, getLatestDocument, getMeeting, getMinutes, getMinutesOrNull, patchMinutes,
} from '../api/stage1'
import type { Document, DocumentVersions, ExportFormat, Meeting, Minutes, RegenerateScope } from '../types/stage1'
import AudioProofreadPanel from '../components/AudioProofreadPanel.vue'
import AllocationPanel from '../components/AllocationPanel.vue'
import ProjectProgressPanel from '../components/ProjectProgressPanel.vue'
import { useProjectSources, useMinuteSources } from '../utils/meetingSources'
import { projectSourcePane } from '../utils/project'
import AppDialog from '../components/AppDialog.vue'
import AuditChangeList from '../components/AuditChangeList.vue'
import AuditDrawer from '../components/AuditDrawer.vue'
import MeetingDialog from '../components/MeetingDialog.vue'
import MeetingVersionReview from '../components/MeetingVersionReview.vue'
import { meetingTime } from '../utils/meetingForm'
import { notifyMinutesChanged } from '../utils/minutesSync'
import MinutesEditor from '../components/MinutesEditor.vue'
import TranscriptInput from '../components/TranscriptInput.vue'
import TranscriptPane from '../components/TranscriptPane.vue'
import { ask, askDraft, useSavedMinutes } from '../utils/decisions'
import { applyRegeneratedSection, documentVersions, draftStatus, regenerateOptions } from '../utils/workbench'
import { draftChanges } from '../utils/auditChanges'
import { taskErrorText } from '../utils/errorText'
import { queue, useBackgroundTask } from '../utils/backgroundTasks'
import { explainBusy, useDraftGuard } from '../utils/draftGuard'
import {
  buildSubmission, draftFrom, emptyMessage, firstEmpty, meetingSummary, savedSource, serverTarget,
  syncSummaryHeaders, type MinutesDraft, type Target,
} from '../utils/minutesDraft'
import { useMeetingDocumentEditor } from '../utils/meetingDocumentEditor'

const route = useRoute()
const router = useRouter()
const id = Number(route.params.id)
const generation = useBackgroundTask('minutes_generate', id)
const generationStatus = computed(() => {
  const progress = generation.progress.value || '正在提交任务…'
  return progress === '正在生成纪要' ? progress : '正在生成纪要 · ' + progress
})
const queueTaskId = computed(() => {
  const value = Number(route.query.task)
  return Number.isSafeInteger(value) && value > 0 ? value : undefined
})
const allocation = ref<InstanceType<typeof AllocationPanel>>()
const citedDoc = ref<Document>()
const deletedDoc = computed(() => citedDoc.value?.is_deleted ? citedDoc.value : undefined)
const tabs = { minutes: '会议纪要', projects: '事项归属', progress: '项目进度' } as const
const tab = computed(() => route.query.tab === 'progress' ? 'progress' : route.query.tab === 'projects' ? 'projects' : 'minutes')
let pendingReveal: AbortController | undefined
const audioOpened = ref(false), audioPanel = ref<InstanceType<typeof AudioProofreadPanel>>()
const allocationOpened = ref(false)
const projectPane = ref<InstanceType<typeof TranscriptPane>>()
const { projectButton, clearProjectSource, showProjectSource, returnToItem } = useProjectSources(id, projectPane)
provide(projectSourcePane, { meetingId: id, active: projectButton, clear: clearProjectSource, show: showProjectSource })
watch(tab, value => {
  if (value === 'projects') allocationOpened.value = true
  clearProjectSource()
}, { immediate: true })
const meeting = ref<Meeting>(), latest = ref<Document>(), minutes = ref<Minutes | null>(null), draft = ref<MinutesDraft>()
const invalid = ref<Target>()
const editInfo = ref(false), infoDialog = ref<InstanceType<typeof MeetingDialog>>()
const loading = ref(true), operation = ref(''), exporting = ref(false)
const audit = ref<'history' | 'draft' | null>(null)
const error = ref(''), message = ref(''), errorCode = ref(0)
const errorBanner = ref<HTMLElement>()
const docInput = ref<InstanceType<typeof TranscriptInput>>()
const docAudio = ref<InstanceType<typeof AudioProofreadPanel>>()
let alive = true
onBeforeUnmount(() => {
  alive = false
  pendingReveal?.abort()
})

const auditDrawer = ref<InstanceType<typeof AuditDrawer>>()
const regenerateOpen = ref(false), guidance = ref('')
const regenerateScope = ref<RegenerateScope>('all')
const regenerateConflict = ref(false)
let regenerateVersions: DocumentVersions
// 打开记录时若恰逢保存请求结束，重新读取已提交的记录。
watch([() => minutes.value?.revision_no, () => latest.value?.id, () => meeting.value?.updated_at], () => {
  void auditDrawer.value?.load()
})
const busy = computed(() => !!operation.value)
const { pane, editor, target, citedItem, active, sourceQuery, focusSource, revealCitation, resetLink, bind, show, pick } =
  useMinuteSources(id, draft, minutes, busy, () => !loading.value && tab.value === 'minutes')
function hasSavedCopy(value: Minutes | null) {
  return value && (value.status === 'saved' || (value.document_id !== null && value.revision_no > 0))
}
const saved = computed(() => Boolean(hasSavedCopy(minutes.value)))
const submission = computed(() => minutes.value && draft.value ? buildSubmission(minutes.value, draft.value) : null)
const confirmedItems = computed(() => new Set(submission.value?.patch.items?.filter(item => item.confirm).map(item => item.id)))
const summaryEdited = computed(() => submission.value?.patch.summary !== undefined || !!submission.value?.patch.summary_source_refs)
const itemsEdited = computed(() => !!(submission.value?.patch.items || submission.value?.patch.delete_item_ids))
const dirty = computed(() => summaryEdited.value || itemsEdited.value)
watch(dirty, changed => { if (changed && message.value === '修改已保存') message.value = '' })
const currentChanges = computed(() => audit.value === 'draft' && dirty.value && minutes.value && draft.value
  ? draftChanges(minutes.value, draft.value) : [])
const exportDisabled = computed(() => !saved.value || exporting.value || (busy.value && dirty.value))
const {
  docEditor, docSource, docError, requireConfirm, docBusy, docDirty, canSaveDocument,
  editDocument, switchDocMode, saveDocument, closeDocument, docConflict, reviewDocument,
} = useMeetingDocumentEditor(id, { latest, minutes, saved, operation, docInput, docAudio, onSaved: documentSaved, feedback })
const hasDraft = computed(() => !!allocation.value?.dirty || dirty.value || docDirty.value || !!audioPanel.value?.dirty || (editInfo.value && !!infoDialog.value?.dirty))
function feedback(cause: unknown) {
  invalid.value = undefined
  errorCode.value = cause instanceof ApiError ? cause.code : 0
  error.value = errorText(cause)
  message.value = ''
}
function clearFeedback() {
  invalid.value = undefined
  error.value = ''
  errorCode.value = 0
  message.value = ''
}
function acceptMinutes(value: Minutes | null, keepSource = false) {
  const previous = draft.value
  minutes.value = value
  draft.value = value && hasSavedCopy(value) ? draftFrom(value) : undefined
  invalid.value = undefined
  const retained = keepSource && active.value && previous && draft.value && savedSource(active.value, previous, draft.value)
  if (retained) active.value = retained
  else resetLink()
}
function reviewedMeeting(doc: Document, copy: Minutes | null) {
  latest.value = doc
  if (meeting.value) meeting.value.has_minutes = !!copy
  // 核对后只更新本次操作的依据，未保存的纪要仍按原版本提交修改。
  if (regenerateOpen.value) reviewGeneration(doc, copy)
  if (docEditor.value) reviewDocument(doc, copy)
  if (!dirty.value && !allocation.value?.dirty) acceptMinutes(copy)
}
async function load(generatingOnEntry = false) {
  loading.value = true
  clearFeedback()
  try {
    // 先查引文版本，已删除会议可直接显示历史原文。其余数据读齐后再替换草稿。
    const source = sourceQuery.value
    citedDoc.value = source ? await getDocument(id, source.document_id) : undefined
    if (deletedDoc.value) return true
    const info = await getMeeting(id)
    const [doc, copy] = await Promise.all([
      info.has_active_document ? (citedDoc.value?.is_active ? citedDoc.value : getLatestDocument(id)) : undefined,
      info.has_minutes && !generatingOnEntry ? getMinutesOrNull(id) : null,
    ])
    meeting.value = info
    latest.value = doc
    acceptMinutes(copy)
    return true
  } catch (cause) {
    feedback(cause)
    return false
  } finally {
    loading.value = false
  }
}
async function openWorkbench() {
  const autogenerate = route.query.generate === '1'
  if (autogenerate) await router.replace({ name: 'workbench', params: { id } })
  if (!(await load(autogenerate)) || !alive) return
  if (autogenerate && meeting.value && !generation.pending()) await generate('ensure')
  else await resumeTasks()
}
let resumedTask: number | undefined
async function resumeTasks() {
  if (!meeting.value || loading.value || !alive) return
  if (route.query.tab === 'audio') audioOpened.value = true
  const taskId = (!route.query.tab && queueTaskId.value) || generation.pending()
  if (taskId && !busy.value && taskId !== resumedTask) {
    resumedTask = taskId
    await generate('ensure', taskId)
  }
}
onMounted(openWorkbench)
watch([queueTaskId, () => route.query.tab, queue], resumeTasks)

watch([sourceQuery, () => route.query.item, focusSource, pane, loading], revealCitation, { flush: 'post' })
async function refreshSyncedMinutes() {
  if (!meeting.value?.has_minutes || dirty.value || busy.value) return
  const previous = minutes.value
  try {
    const fresh = await getMinutesOrNull(id)
    // 过期纪要会收起归属面板，不能让异步回读卸载仍有草稿的表单。
    if (allocation.value?.dirty && (!fresh || fresh.needs_regenerate)) return
    if (alive && !dirty.value && !busy.value && minutes.value === previous) acceptMinutes(fresh)
  } catch (cause) {
    feedback(cause)
  }
}
async function allocationConfirmed() {
  const previous = meeting.value
  try {
    const [fresh] = await Promise.all([getMeeting(id), refreshSyncedMinutes()])
    if (alive && previous === meeting.value) meeting.value = fresh
  } catch (cause) {
    feedback(cause)
  }
}
async function audioConfirmed(doc: Document) {
  latest.value = doc
  if (meeting.value) {
    meeting.value.has_active_document = true
    meeting.value.latest_speech_job_status = 'confirmed'
  }
  if (minutes.value && saved.value) minutes.value.needs_regenerate = true
  await refreshSyncedMinutes()
}
function flagEmpty(key: Target, cause?: ApiError) {
  if (!draft.value) return
  const detail = emptyMessage(draft.value, key)
  if (!detail && cause) return feedback(cause)
  if (audit.value === 'draft') audit.value = null
  invalid.value = key
  errorCode.value = 42210
  error.value = detail
  message.value = ''
  void editor.value?.locate(key)
}
function corrected(key: Target) {
  if (invalid.value === key) clearFeedback()
}
async function save() {
  if (!dirty.value) return true
  if (busy.value || !minutes.value || !draft.value || !submission.value) return false
  // 上一次改期已落库但回读中断时，先补读版本，再提交当前草稿。
  if (retryHeaderFor === minutes.value && meeting.value && !(await syncMinutesHeader(minutes.value, meeting.value))) {
    await revealSaveError()
    return false
  }
  const missing = firstEmpty(draft.value)
  if (missing !== undefined) {
    flagEmpty(missing)
    await revealSaveError()
    return false
  }
  const { patch, itemKeys } = submission.value
  clearFeedback()
  operation.value = 'save'
  try {
    acceptMinutes(await patchMinutes(minutes.value.id, patch), true)
    notifyMinutesChanged()
    if (audit.value === 'draft') audit.value = null
    message.value = '修改已保存'
    scrollToTop()
    return true
  } catch (cause) {
    const target = cause instanceof ApiError && cause.code === 42210 ? serverTarget(cause.data, itemKeys) : undefined
    if (target !== undefined && cause instanceof ApiError) flagEmpty(target, cause)
    else feedback(cause)
    return false
  } finally {
    operation.value = ''
    if (error.value) await revealSaveError()
  }
}

async function revealSaveError() {
  if (audit.value === 'draft') audit.value = null
  await nextTick()
  const banner = errorBanner.value
  if (!banner) return
  const focusTarget = banner.querySelector<HTMLElement>('button:not(:disabled)') ?? banner
  focusTarget.focus({ preventScroll: true })
  banner.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

async function reload() {
  if (busy.value || loading.value) return
  if (hasDraft.value && await ask({ title: '重新载入已保存版本？', message: '载入成功后，将放弃本页草稿并显示最新保存的纪要。', accept: '放弃草稿并重新载入', danger: true }) !== 'accept') return
  if (await load()) docEditor.value = false
}
function reviewGeneration(doc: Document | undefined, copy: Minutes | null) {
  regenerateVersions = documentVersions(doc, copy, 'regenerate')
  regenerateConflict.value = false
}
function closeRegenerate() {
  regenerateOpen.value = false
  guidance.value = ''
}
async function openRegenerate(scope: RegenerateScope) {
  if (busy.value || loading.value) return
  if (scope === 'summary' && !(await useSavedMinutes('summary', dirty.value, save))) return
  reviewGeneration(latest.value, minutes.value)
  regenerateScope.value = scope
  regenerateOpen.value = true
}
function confirmRegenerate() {
  if (regenerateOpen.value && !regenerateConflict.value) return generate('regenerate')
}
function acceptGenerated(result: Minutes, scope?: RegenerateScope) {
  if (!scope || scope === 'all' || !minutes.value || !draft.value) return acceptMinutes(result)
  if (result.revision_no !== minutes.value.revision_no + 1) {
    // 另一个窗口也已保存。保留草稿的旧版本号，防止下一次 PATCH 覆盖并发修改。
    const keepEdits = scope === 'summary' ? itemsEdited.value : summaryEdited.value
    if (keepEdits) {
      errorCode.value = 40901
      error.value = '已有其他人保存了新版本。当前草稿已保留，请核对后重新载入已保存版本。'
    } else acceptMinutes(result)
    return
  }
  minutes.value = result
  applyRegeneratedSection(draft.value, result, scope)
  editor.value?.finishRegeneratedSection(scope)
  resetLink()
}
async function generate(mode: 'ensure' | 'regenerate', existingTask?: number) {
  if (busy.value || loading.value) return
  if (mode === 'ensure' && dirty.value && !existingTask) return
  const scope = mode === 'regenerate' ? regenerateScope.value : undefined
  generation.resetProgress()
  operation.value = 'generate'
  clearFeedback()
  target.value = null
  try {
    const task = existingTask ?? await generateMinutes(id, mode === 'regenerate' ? {
      mode, scope, confirm_overwrite: true, guidance: guidance.value.trim() || undefined, ...regenerateVersions,
    } : { mode })
    // 通过版本校验并成功入队后才清空提示，冲突时原弹窗仍可编辑。
    if (mode === 'regenerate') closeRegenerate()
    const taskId = typeof task === 'number' ? task : task.id
    resumedTask = taskId
    const result = await generation.follow(task)
    if (!result || !alive) return
    notifyMinutesChanged()
    // 从队列打开的可能是较早的一次生成，始终展示现行纪要并保留本地编辑。
    if (existingTask) {
      const latestCopy = await getMinutes(id)
      if (!alive) return
      if (!dirty.value) acceptMinutes(latestCopy)
      else {
        error.value = '纪要已更新，当前编辑已保留，请核对后重新载入。'
        errorCode.value = 40901
      }
    } else acceptGenerated(result, scope)
    generation.forget(taskId)
    // 生成可能回填参会人，另一个窗口也可能更换原文，分别应用成功的回读结果。
    const failures = await refreshMeetingDocument()
    if (error.value) return
    if (failures) error.value = '纪要已生成，' + failures
    else message.value = scope ? regenerateOptions[scope].success : '纪要已就绪'
  } catch (cause) {
    if (mode === 'regenerate' && cause instanceof ApiError && cause.code === 40901) {
      regenerateOpen.value = true
      regenerateConflict.value = true
      return
    }
    if (mode === 'regenerate') closeRegenerate()
    feedback(cause)
    if (cause instanceof ApiError && cause.code === 40905 && meeting.value?.latest_speech_job_status) audioOpened.value = true
  } finally {
    operation.value = ''
  }
}

async function refreshMeetingDocument() {
  const [info, doc] = await Promise.allSettled([getMeeting(id), getLatestDocument(id)])
  const failures = []
  if (info.status === 'fulfilled') meeting.value = info.value
  else failures.push('会议信息')
  if (doc.status === 'fulfilled') latest.value = doc.value
  else failures.push('最新原文')
  return failures.length ? '暂时无法刷新' + failures.join('和') + '，请稍后重新载入。' : ''
}

async function documentSaved(fromAudio: boolean) {
  target.value = null
  clearFeedback()
  if (fromAudio && meeting.value) meeting.value.latest_speech_job_status = 'confirmed'
  // 草稿保留原版本号，下次保存时仍能发现并发修改。
  if (minutes.value && saved.value) minutes.value.needs_regenerate = true
  if (meeting.value?.has_minutes && !dirty.value) {
    try {
      acceptMinutes(await getMinutesOrNull(id))
    } catch {
      error.value = '原文已保存，暂时无法刷新纪要状态，请稍后重新载入。'
    }
  }
  if (fromAudio) {
    const failures = await refreshMeetingDocument()
    if (failures && !error.value) error.value = '原文已保存，' + failures
  }
}

function switchTab(value: keyof typeof tabs) {
  return router.replace({ path: route.path, query: { tab: value === 'minutes' ? undefined : value } })
}
// 浏览器后退会先移动历史指针。校验未通过时，等路由恢复当前记录再更新页签，
// 避免 replace 把来源项目页的历史记录改写成会议页。
function revealFailedTab(value: keyof typeof tabs) {
  pendingReveal?.abort()
  async function reveal() {
    if (!alive) return
    if (tab.value !== value) await switchTab(value)
    await nextTick()
    if (value === 'projects') await allocation.value?.revealError()
    else await revealSaveError()
  }
  const current = window.history?.state?.current
  if (!current || current === route.fullPath) return reveal()
  pendingReveal = new AbortController()
  window.addEventListener('popstate', reveal, { once: true, signal: pendingReveal.signal })
}

async function closeAudio() {
  if (audioPanel.value?.busy) return
  if (audioPanel.value?.dirty) {
    const choice = await askDraft()
    if (choice === 'cancel' || (choice === 'accept' && !await audioPanel.value.save())) return
  }
  audioOpened.value = false
  if (route.query.tab === 'audio') void router.replace({ path: route.path, query: { ...route.query, tab: undefined, task: undefined } })
}

const leaveBusy = computed(() => (docBusy.value && (operation.value !== 'generate' || dirty.value)) ||
  !!allocation.value?.busy || !!infoDialog.value?.busy || !!audioPanel.value?.busy || (loading.value && !!meeting.value))
async function saveBeforeLeave() {
  if (leaveBusy.value) return explainBusy()
  if (editInfo.value && infoDialog.value?.dirty && !(await infoDialog.value.save())) return false
  // 编辑弹窗发出保存事件后，先等新抬头和版本号到达，再提交纪要草稿。
  if (headerRefresh && !(await headerRefresh)) return false
  if (audioPanel.value?.dirty && !(await audioPanel.value.save())) return false
  if (allocation.value?.dirty && !(await allocation.value.save())) {
    await revealFailedTab('projects')
    return false
  }
  if (docDirty.value && !(await saveDocument())) return false
  if (dirty.value && !(await save())) {
    await revealFailedTab('minutes')
    return false
  }
  return true
}
useDraftGuard(hasDraft, leaveBusy, saveBeforeLeave)

let headerRefresh: Promise<boolean> | undefined, retryHeaderFor: Minutes | undefined
function meetingSaved(value: Meeting) {
  editInfo.value = false
  return updateMeetingInfo(value)
}
function updateMeetingInfo(value: Meeting) {
  const previous = meeting.value, base = minutes.value
  meeting.value = value
  if (!previous || !value.has_minutes || !base || (previous.title === value.title && meetingTime(previous) === meetingTime(value))) return
  return syncMinutesHeader(base, value)
}
function syncMinutesHeader(base: Minutes, value: Meeting) {
  clearFeedback()
  retryHeaderFor = undefined
  operation.value = 'meetingInfo'
  headerRefresh = refreshMinutesHeader(base, value).finally(() => {
    headerRefresh = undefined
    operation.value = ''
  })
  return headerRefresh
}
async function refreshMinutesHeader(base: Minutes, value: Meeting) {
  try {
    const fresh = await getMinutes(id)
    if (!alive || minutes.value !== base) return true
    if (!dirty.value || !draft.value) {
      acceptMinutes(fresh, true)
      return true
    }
    // 只有服务端恰好更新了本次会议抬头，才能把仍在编辑的草稿移到新版本。
    const expected = meetingSummary(base.summary, value)
    if (fresh.id !== base.id || fresh.summary !== expected ||
        fresh.revision_no !== base.revision_no + Number(expected !== base.summary)) {
      feedback(new ApiError(409, 40901, '已有其他人保存了新版本'))
      return false
    }
    draft.value.summary = syncSummaryHeaders(draft.value.summary, base.summary, fresh.summary)
    // 新的改期提醒不能沿用改期前点过的确认。
    const prior = new Map(base.date_change_warnings?.map(w => [w.item_id, w.suggested_due_display]))
    const changedDates = new Set(fresh.date_change_warnings?.filter(w => w.suggested_due_display !== prior.get(w.item_id)).map(w => w.item_id))
    for (const row of draft.value.rows) if (changedDates.has(row.id)) delete row.confirmRequested
    Object.assign(base, { revision_no: fresh.revision_no, summary: fresh.summary, updated_at: fresh.updated_at,
      date_change_warnings: fresh.date_change_warnings })
    return true
  } catch {
    retryHeaderFor = base
    error.value = '会议信息已保存，暂时无法刷新纪要。请稍后重试。'
    return false
  }
}
async function dismissWarnings() {
  if (busy.value || !minutes.value) return
  operation.value = 'dismissWarnings'
  try {
    const fresh = await dismissDateWarnings(id)
    if (dirty.value) minutes.value.date_change_warnings = fresh.date_change_warnings
    else acceptMinutes(fresh)
  } catch (cause) {
    feedback(cause)
  } finally {
    operation.value = ''
  }
}
async function exportFile(format: ExportFormat) {
  if (exportDisabled.value || !minutes.value || !meeting.value) return
  if (!(await useSavedMinutes('export', dirty.value, save))) return
  exporting.value = true
  try {
    const { blob, filename } = await exportMinutes(minutes.value.id, format, meeting.value)
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = filename
    document.body.append(link)
    link.click()
    link.remove()
    window.setTimeout(() => URL.revokeObjectURL(link.href), 10_000)
    message.value = '已导出 ' + format.toUpperCase() + ' 文件'
  } catch (cause) {
    feedback(cause)
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <button class="back-link" type="button" @click="goBack(router, '/meetings')">← 返回</button>
  <p v-if="loading" class="paper empty" role="status">正在载入会议工作台…</p>
  <div v-if="error && !editInfo" ref="errorBanner" tabindex="-1" class="notice error" role="alert">{{ error }}
    <button v-if="invalid !== undefined" @click="editor?.locate(invalid)">定位到该项</button>
    <button v-else-if="!meeting || errorCode === 40901 || errorCode === 40902 || errorCode === 0" :disabled="busy || loading" @click="reload">
      {{ errorCode === 40901 ? '重新载入已保存版本' : '重新载入' }}</button>
    <button v-else-if="errorCode === 40908" :disabled="busy" @click="openRegenerate(regenerateScope)">确认覆盖…</button>
  </div>
  <template v-if="deletedDoc && !loading">
    <h1>历史会议原文</h1><p class="notice amber">来源会议已删除，仍可核对引用的历史原文。</p>
    <TranscriptPane ref="pane" :latest="deletedDoc" :bound-id="null" :picking="false" :busy="false" readonly />
  </template>
  <template v-else-if="meeting && !loading">
    <MeetingWorkbenchHeader
      :meeting="meeting" :minutes="minutes" :latest="latest" :show-minutes-actions="tab === 'minutes'"
      :operation="operation" :saved="saved" :exporting="exporting" :export-disabled="exportDisabled"
      @audio="audioOpened = true" @edit="editInfo = true" @history="audit = 'history'"
      @regenerate="openRegenerate" @export="exportFile"
    />
    <div class="work-tabs meeting-tabs" aria-label="会议工作台页签"><button v-for="(label, value) in tabs" :key="value" :aria-pressed="tab === value" :disabled="busy && operation !== 'generate'" @click="switchTab(value)">{{ label }}</button></div>
    <AppDialog v-if="audioOpened" title="原录音校对" wide @cancel="closeAudio">
      <AudioProofreadPanel ref="audioPanel" :meeting-id="id" :latest="latest" :minutes="minutes" :task-id="route.query.tab === 'audio' ? queueTaskId : undefined"
        @confirmed="audioConfirmed" @reviewed="reviewedMeeting" @status="meeting.latest_speech_job_status = $event" />
    </AppDialog>
    <div v-show="tab !== 'minutes'" class="work-grid project-work-grid">
      <div class="project-work-left">
        <div v-if="allocationOpened" v-show="tab === 'projects'" class="panel-stack">
          <template v-if="saved && !minutes?.needs_regenerate">
            <p v-if="dirty" class="notice amber">项目归属使用已保存的纪要。请先保存需要归入项目的修改。</p>
            <AllocationPanel ref="allocation" :revision="minutes?.revision_no" :task-id="route.query.tab === 'projects' ? queueTaskId : undefined"
              :meeting-id="id" @confirmed="allocationConfirmed" @reviewed="refreshSyncedMinutes" />
          </template><p v-else class="notice amber">请先在会议纪要页生成与最新原文对应的纪要，再确认事项归属。</p>
        </div>
        <ProjectProgressPanel v-if="tab === 'progress'" :meeting-id="id" @allocate="switchTab('projects')" />
      </div>
      <TranscriptPane v-if="latest && tab !== 'minutes'" ref="projectPane" :latest="latest" :bound-id="minutes?.document_id ?? null"
        :picking="false" :busy="false" readonly @change-version="clearProjectSource">
        <template #navigation><button v-if="projectButton" type="button" class="return-item" @click="returnToItem">返回事项</button></template>
      </TranscriptPane>
    </div>
    <div v-show="tab === 'minutes'">
      <p v-if="meeting.latest_speech_job_status && meeting.latest_speech_job_status !== 'confirmed'" class="notice amber">
        请先在原录音中确认校对稿，再生成纪要。</p>
      <p v-else-if="!latest" class="notice amber">尚未添加会议原文。</p>
      <ProgressBar v-if="operation === 'generate'" :label="generationStatus" :task="generation.currentTask.value" />
      <section v-if="minutes?.date_change_warnings?.length" class="notice amber date-warnings">
        <div class="section-head"><h3>会议日期已更改，请核对行动项的截止时间</h3>
          <button :disabled="busy" @click="dismissWarnings">已核对，关闭提醒</button></div>
        <article v-for="warning in minutes.date_change_warnings" :key="warning.item_id">
          <strong>{{ warning.content }}</strong><p>原话：{{ warning.due_date_raw }}</p>
          <p>当前截止时间：{{ warning.current_due_display || '未填写' }} · 按新会议日期推算：{{ warning.suggested_due_display }}</p>
          <button :disabled="busy" @click="editor?.locate(warning.item_id)">定位编辑</button>
          <span v-if="confirmedItems.has(warning.item_id)" class="tag">已核对，待保存</span>
        </article>
      </section>
      <div class="work-toolbar">
        <span class="draft-status" :class="{ changed: dirty || minutes?.needs_regenerate || minutes?.summary_needs_regenerate }"><i></i>{{ draftStatus(minutes, dirty, saved) }}</span>
        <div class="toolbar-actions">
          <button v-if="!saved" class="primary" :disabled="busy || !latest || (!!meeting.latest_speech_job_status && meeting.latest_speech_job_status !== 'confirmed')" @click="generate('ensure')">{{ operation === 'generate' ? '生成中…' : '生成摘要' }}</button>
          <template v-else>
            <button @click="audit = 'draft'">本次修改记录</button>
            <button class="primary" :disabled="busy || !dirty" @click="save">{{ operation === 'save' ? '保存中…' : '保存修改' }}</button>
          </template>
        </div>
      </div>
      <p v-if="minutes?.needs_regenerate" class="notice amber">原文已改，待重新生成。当前纪要的出处仍指向生成时的原文。</p>
      <p v-if="minutes?.summary_needs_regenerate" class="notice amber">事项已更新，会议摘要尚未同步，可点击「重新生成 ▾ → 重新生成摘要」按需刷新。</p>
      <p v-if="minutes?.last_generation_error && !minutes.needs_regenerate && !error && !message" class="notice error">{{ taskErrorText(minutes.last_generation_error, '上次生成未能完成，请重试') }}</p>
      <p v-if="message && !error" class="notice success" role="status">{{ message }}</p>
      <div class="work-grid" :class="{ 'with-save-bar': dirty }">
        <MinutesEditor v-if="draft && minutes" ref="editor" v-model="draft" :saved-summary="minutes.summary" :busy="busy" :can-bind="!!minutes?.document_id" :active="active" :cited-item="citedItem" :invalid="invalid"
          @show="show" @bind="bind" @reset-link="resetLink" @corrected="corrected" @invalid="flagEmpty" />
        <section v-else class="paper empty">
          <div class="document-symbol" aria-hidden="true"><i></i><i></i><i></i></div>
          <h2>{{ operation === 'generate' || minutes?.status === 'generating' ? '正在生成纪要' : '尚无已保存纪要' }}</h2>
          <p>生成后可在此核对摘要、结论、议题和行动项。</p>
        </section>
        <TranscriptPane v-if="latest" ref="pane" :class="{ 'source-landing': focusSource }" :latest="latest" :cited="citedDoc" :bound-id="minutes?.document_id ?? null" :picking="target !== null" :busy="busy"
          @edit="editDocument" @pick="pick" @cancel="resetLink()" @change-version="resetLink()">
          <template #navigation><button v-if="focusSource && citedItem !== undefined" type="button" class="return-item" @click="editor?.revealItem(citedItem)">返回事项</button></template>
        </TranscriptPane>
      </div>
      <div v-if="dirty" class="floating-save">
        <span>有未保存的修改</span>
        <div class="toolbar-actions"><button @click="audit = 'draft'">本次修改记录</button><button class="primary" :disabled="busy" @click="save">{{ operation === 'save' ? '保存中…' : '保存修改' }}</button></div>
      </div>
    </div>
  </template>
  <MeetingDialog v-if="editInfo && meeting" ref="infoDialog" :meeting="meeting" @close="editInfo = false" @saved="meetingSaved" @reviewed="updateMeetingInfo" />
  <AppDialog v-if="regenerateOpen" :title="regenerateOptions[regenerateScope].title" :close-disabled="busy" compact @cancel="closeRegenerate">
    <p class="dialog-message">{{ regenerateOptions[regenerateScope].description }}</p>
    <p v-if="regenerateScope === 'summary' && summaryEdited" class="notice amber">当前未保存的摘要编辑也会被覆盖。</p>
    <p v-if="regenerateScope === 'items' && itemsEdited" class="notice amber">当前未保存的事项编辑也会被覆盖。</p>
    <label class="guidance-field">补充提示（选填）
      <textarea v-model="guidance" :disabled="busy" maxlength="1000" rows="3" placeholder="例如：重点说明会议讨论的预算限制"></textarea>
    </label>
    <MeetingVersionReview :meeting-id="id" :conflict="regenerateConflict" @loaded="reviewedMeeting" />
    <template #actions><button :disabled="busy" @click="closeRegenerate">取消</button>
      <button class="danger" :disabled="busy || regenerateConflict" @click="confirmRegenerate">确认重新生成</button></template>
  </AppDialog>
  <AppDialog v-if="docEditor" title="编辑原文" wide @cancel="closeDocument">
    <fieldset :disabled="docBusy">
      <TranscriptInput ref="docInput" v-model="docSource" :error="docError" :change-mode="switchDocMode" @clear="docError = ''">
        <template #audio><AudioProofreadPanel v-if="docSource.mode === 'audio'" ref="docAudio" /></template>
      </TranscriptInput>
    </fieldset>
    <MeetingVersionReview :meeting-id="id" :conflict="docConflict" @loaded="reviewedMeeting" />
    <p v-if="saved || requireConfirm" class="notice amber">保存新版原文后，当前纪要的出处仍指向原版本，可再点击「重新生成」更新纪要。</p>
    <template #actions><button :disabled="docBusy" @click="closeDocument">取消</button>
      <button class="primary" :disabled="!canSaveDocument" @click="saveDocument">保存新版原文</button></template>
  </AppDialog>
  <AppDialog v-if="audit === 'draft'" drawer title="本次修改记录" @cancel="audit = null">
    <AuditChangeList v-if="currentChanges.length" :groups="currentChanges" />
    <p v-else class="meta">{{ dirty ? '摘要正文和卡片内容与上次保存时相同' : '当前还没有未保存的修改' }}</p>
    <template v-if="dirty" #actions><button class="primary" :disabled="busy" @click="save">{{ operation === 'save' ? '保存中…' : '保存修改' }}</button></template>
  </AppDialog>
  <AuditDrawer v-if="audit === 'history'" ref="auditDrawer" :meeting-id="id" @close="audit = null" />
</template>
