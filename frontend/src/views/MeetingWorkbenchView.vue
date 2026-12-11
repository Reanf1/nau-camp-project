<script setup lang="ts">
import ProgressBar from '../components/ProgressBar.vue'
import { goBack, scrollToTop } from '../utils/navigation'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, provide, ref, watch } from 'vue'
import { ElDropdown, ElDropdownMenu, ElDropdownItem } from 'element-plus'
import 'element-plus/es/components/dropdown/style/css'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, errorText } from '../api/client'
import {
  dismissDateWarnings, exportMinutes, generateMinutes, getDocument, getLatestDocument, getMeeting, getMinutes, patchMinutes, replaceDocument,
} from '../api/stage1'
import type { Document, ExportFormat, Meeting, Minutes, RegenerateScope, Ref as Source } from '../types/stage1'
import AudioProofreadPanel from '../components/AudioProofreadPanel.vue'
import AllocationPanel from '../components/AllocationPanel.vue'
import ProjectProgressPanel from '../components/ProjectProgressPanel.vue'
import type { ProjectRef } from '../types/stage2'
import { projectSourcePane, querySource } from '../utils/project'
import AppDialog from '../components/AppDialog.vue'
import AuditChangeList from '../components/AuditChangeList.vue'
import AuditDrawer from '../components/AuditDrawer.vue'
import MeetingDialog from '../components/MeetingDialog.vue'
import { localMinute, meetingModelLabel, meetingTime } from '../utils/meetingForm'
import { notifyMinutesChanged } from '../utils/minutesSync'
import MinutesEditor from '../components/MinutesEditor.vue'
import TranscriptInput from '../components/TranscriptInput.vue'
import TranscriptPane from '../components/TranscriptPane.vue'
import { ask, askDraft, useSavedMinutes } from '../utils/decisions'
import { applyRegeneratedSection, draftStatus, regenerateOptions } from '../utils/workbench'
import { draftChanges } from '../utils/auditChanges'
import { userErrorText } from '../utils/errorText'
import { queue, useBackgroundTask } from '../utils/backgroundTasks'
import { explainBusy, useDraftGuard } from '../utils/draftGuard'
import { citedMinute, buildSubmission, draftFrom, emptyMessage, firstEmpty, meetingSummary, savedSource, serverTarget, sourceKey, syncSummaryHeaders, toggleSource, type ActiveSource, type MinutesDraft, type Target } from '../utils/minutesDraft'
import { limitsKey, newTranscript, validatedSource, type TranscriptForm } from '../utils/transcript'

const route = useRoute(), router = useRouter(), id = Number(route.params.id)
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
function switchTab(value: keyof typeof tabs) {
  return router.replace({ path: route.path, query: { tab: value === 'minutes' ? undefined : value } })
}
// 浏览器后退会先移动历史指针。校验未通过时，等路由恢复当前记录再更新页签，
// 避免 replace 把来源项目页的历史记录改写成会议页。
let pendingReveal: AbortController | undefined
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
const audioOpened = ref(false), audioPanel = ref<InstanceType<typeof AudioProofreadPanel>>()
async function closeAudio() {
  if (audioPanel.value?.busy) return
  if (audioPanel.value?.dirty) {
    const choice = await askDraft()
    if (choice === 'cancel' || (choice === 'accept' && !await audioPanel.value.save())) return
  }
  audioOpened.value = false
  if (route.query.tab === 'audio') void router.replace({ path: route.path, query: { ...route.query, tab: undefined, task: undefined } })
}
const allocationOpened = ref(false)
const projectPane = ref<InstanceType<typeof TranscriptPane>>(), projectButton = ref<string | null>(null)
let sourceRequest = 0
function clearProjectSource() {
  ++sourceRequest
  projectButton.value = null
  projectPane.value?.clearHighlight()
}
async function showProjectSource(button: string, source: ProjectRef) {
  const deselect = projectButton.value === button
  clearProjectSource()
  if (deselect) return
  const turn = sourceRequest
  projectButton.value = button
  const shown = await projectPane.value?.display(source.document_id, source, source.meeting_id ?? id)
  if (turn !== sourceRequest) return
  if (!shown) projectButton.value = null
  else if (window.matchMedia('(max-width: 880px)').matches) projectPane.value?.scrollToSource()
}
function returnToItem() {
  const button = projectButton.value && document.getElementById(projectButton.value)
  if (button) {
    button.focus({ preventScroll: true })
    button.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
}
provide(projectSourcePane, { meetingId: id, active: projectButton, clear: clearProjectSource, show: showProjectSource })
watch(tab, value => {
  if (value === 'projects') allocationOpened.value = true
  clearProjectSource()
}, { immediate: true })
const sourceQuery = computed(() => querySource(route.query))
const focusSource = computed(() => route.query.focus === 'source' && !!sourceQuery.value)
const limits = inject(limitsKey)
const meeting = ref<Meeting>(), latest = ref<Document>(), minutes = ref<Minutes | null>(null), draft = ref<MinutesDraft>()
const pane = ref<InstanceType<typeof TranscriptPane>>(), target = ref<number | 'summary' | null>(null)
const editor = ref<InstanceType<typeof MinutesEditor>>(), invalid = ref<Target>()
const citedItem = ref<Target>()
const active = ref<ActiveSource | null>(null), editInfo = ref(false), infoDialog = ref<InstanceType<typeof MeetingDialog>>()
let selection = 0, pendingKey: Target | null = null
const loading = ref(true), operation = ref(''), exporting = ref(false)
const audit = ref<'history' | 'draft' | null>(null)
const error = ref(''), message = ref(''), errorCode = ref(0)
const errorBanner = ref<HTMLElement>()
const docInput = ref<InstanceType<typeof TranscriptInput>>()
const docAudio = ref<InstanceType<typeof AudioProofreadPanel>>()
const docEditor = ref(false), docSource = ref(newTranscript()), docError = ref(''), requireConfirm = ref(false)
let alive = true
onBeforeUnmount(() => { alive = false; pendingReveal?.abort() })

const auditDrawer = ref<InstanceType<typeof AuditDrawer>>()
const regenerateOpen = ref(false), guidance = ref('')
const regenerateScope = ref<RegenerateScope>('all')
// 打开记录时若恰逢保存请求结束，重新读取已提交的记录。
watch([() => minutes.value?.revision_no, () => latest.value?.id, () => meeting.value?.updated_at], () => {
  void auditDrawer.value?.load()
})
const lastModified = computed(() => {
  const times = [meeting.value?.updated_at, minutes.value?.updated_at, latest.value?.created_at]
  const newest = times.filter((time): time is string => !!time).sort((a, b) => Date.parse(b) - Date.parse(a))[0]
  return newest ? localMinute(newest) : '未记录'
})
const busy = computed(() => !!operation.value)
function hasSavedCopy(value: Minutes | null) {
  return value && (value.status === 'saved' || (value.document_id !== null && value.revision_no > 0))
}
const saved = computed(() => Boolean(hasSavedCopy(minutes.value)))
const submission = computed(() => minutes.value && draft.value ? buildSubmission(minutes.value, draft.value) : null)
const dirty = computed(() => Boolean(submission.value && Object.keys(submission.value.patch).length > 1))
watch(dirty, changed => { if (changed && message.value === '修改已保存') message.value = '' })
const currentChanges = computed(() => audit.value === 'draft' && dirty.value && minutes.value && draft.value
  ? draftChanges(minutes.value, draft.value) : [])
const exportDisabled = computed(() => !saved.value || exporting.value || (busy.value && dirty.value))
const docBusy = computed(() => busy.value || docSource.value.reading || !!docAudio.value?.busy)
const docDirty = computed(() => {
  if (!docEditor.value) return false
  if (docSource.value.mode === 'audio') return !!docAudio.value?.hasFile
  if (docSource.value.mode === 'file') return !!docSource.value.file
  return docSource.value.text !== latest.value?.raw_text
})
const canSaveDocument = computed(() => !docBusy.value && docDirty.value &&
  (docSource.value.mode !== 'audio' || !!docAudio.value?.ready))
const hasDraft = computed(() => !!allocation.value?.dirty || dirty.value || docDirty.value || !!audioPanel.value?.dirty || (editInfo.value && !!infoDialog.value?.dirty))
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
function acceptMinutes(value: Minutes | null, keepSource = false) {
  const previous = draft.value
  minutes.value = value
  draft.value = value && hasSavedCopy(value) ? draftFrom(value) : undefined
  invalid.value = undefined
  const retained = keepSource && active.value && previous && draft.value && savedSource(active.value, previous, draft.value)
  if (retained) active.value = retained
  else resetLink()
}
async function fetchMinutes() {
  try { return await getMinutes(id) }
  catch (cause) {
    if (cause instanceof ApiError && cause.httpStatus === 404 && cause.code === 40401) return null
    throw cause
  }
}
async function load(generatingOnEntry = false) {
  loading.value = true
  clearFeedback()
  try {
    // 三份数据全部成功才替换快照；刷新失败不清除原来的编辑内容。
    // 历史文档自带会议软删状态；已删除会议无需请求普通详情接口。
    const source = sourceQuery.value
    citedDoc.value = source ? await getDocument(id, source.document_id) : undefined
    if (deletedDoc.value) return true
    const info = await getMeeting(id)
    const [doc, copy] = await Promise.all([
      info.has_active_document ? (citedDoc.value?.is_active ? citedDoc.value : getLatestDocument(id)) : undefined,
      info.has_minutes && !generatingOnEntry ? fetchMinutes() : null,
    ])
    meeting.value = info; latest.value = doc
    acceptMinutes(copy)
    return true
  } catch (cause) { feedback(cause); return false }
  finally { loading.value = false }
}
async function openWorkbench() {
  const autogenerate = route.query.generate === '1'
  if (autogenerate) await router.replace({ name: 'workbench', params: { id } })
  if (await load(autogenerate) && alive) {
    if (autogenerate && meeting.value && !generation.pending()) await generate('ensure')
    else await resumeTasks()
  }
}
let resumedTask: number | undefined
async function resumeTasks() {
  if (!meeting.value || loading.value || !alive) return
  if (route.query.tab === 'audio') audioOpened.value = true
  const taskId = (!route.query.tab && queueTaskId.value) || generation.pending()
  if (taskId && !busy.value && taskId !== resumedTask) {
    resumedTask = taskId
    await generate('ensure', undefined, undefined, taskId)
  }
}
onMounted(openWorkbench)
watch([queueTaskId, () => route.query.tab, queue], resumeTasks)

// 同一路径的不同查询参数不会重建页面，等待原文面板挂载后再按版本和码点定位。
async function revealCitation() {
  const source = sourceQuery.value, item = route.query.item, panel = pane.value
  if ((!source && !item) || loading.value || tab.value !== 'minutes') return
  const turn = ++selection
  const found = draft.value && citedMinute(draft.value, item, source)
  active.value = found?.link ?? null
  citedItem.value = found?.target
  await nextTick()
  if (turn !== selection || panel !== pane.value) return
  const excerpt = source ?? found?.link?.source
  // 单列布局只有一个落点。「查看出处」停在原句，会议名称链接停在纪要卡片。
  const centerExcerpt = focusSource.value && window.matchMedia('(max-width: 880px)').matches
  const shown = excerpt && await panel?.display(excerpt.document_id, excerpt, found ? id : undefined, centerExcerpt)
  if (turn === selection && found && !(centerExcerpt && shown)) editor.value?.revealItem(found.target)
}
watch([sourceQuery, () => route.query.item, focusSource, pane, loading], revealCitation, { flush: 'post' })
async function refreshSyncedMinutes() {
  if (!meeting.value?.has_minutes || dirty.value || busy.value) return
  const previous = minutes.value
  try {
    const fresh = await fetchMinutes()
    if (alive && !dirty.value && !busy.value && minutes.value === previous) acceptMinutes(fresh)
  } catch (cause) { feedback(cause) }
}
async function allocationConfirmed() {
  const previous = meeting.value
  try {
    const [fresh] = await Promise.all([getMeeting(id), refreshSyncedMinutes()])
    if (alive && previous === meeting.value) meeting.value = fresh
  } catch (cause) { feedback(cause) }
}
async function audioConfirmed(doc: Document) {
  latest.value = doc
  if (meeting.value) { meeting.value.has_active_document = true; meeting.value.latest_speech_job_status = 'confirmed' }
  if (minutes.value && saved.value) minutes.value.needs_regenerate = true
  await refreshSyncedMinutes()
}
function flagEmpty(key: Target, cause?: ApiError) {
  if (!draft.value) return
  const detail = emptyMessage(draft.value, key)
  if (!detail && cause) { feedback(cause); return }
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
  if (missing !== undefined) { flagEmpty(missing); await revealSaveError(); return false }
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
function closeRegenerate() {
  regenerateOpen.value = false
  guidance.value = ''
}
async function openRegenerate(scope: RegenerateScope) {
  if (busy.value || loading.value) return
  if (scope === 'summary' && !(await useSavedMinutes('summary', dirty.value, save))) return
  regenerateScope.value = scope
  regenerateOpen.value = true
}
function confirmRegenerate() {
  const text = guidance.value
  closeRegenerate()
  void generate('regenerate', regenerateScope.value, text)
}
function acceptGenerated(result: Minutes, scope?: RegenerateScope) {
  if (!scope || scope === 'all' || !minutes.value || !draft.value) { acceptMinutes(result); return }
  if (result.revision_no !== minutes.value.revision_no + 1) {
    // 另一个窗口也已保存。保留草稿的旧版本号，防止下一次 PATCH 覆盖并发修改。
    const patch = submission.value?.patch
    const keepEdits = scope === 'summary' ? patch?.items || patch?.delete_item_ids
      : patch?.summary !== undefined || patch?.summary_source_refs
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
async function generate(mode: 'ensure' | 'regenerate', scope?: RegenerateScope, instructions?: string, existingTask?: number) {
  if (busy.value || loading.value) return
  if (mode === 'ensure' && dirty.value && !existingTask) return
  generation.currentTask.value = undefined
  generation.progress.value = ''
  operation.value = 'generate'; clearFeedback(); target.value = null
  try {
    const task = existingTask ?? await generateMinutes(id, mode, mode === 'regenerate', instructions, scope)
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
      else { error.value = '纪要已更新，当前编辑已保留，请核对后重新载入。'; errorCode.value = 40901 }
    } else acceptGenerated(result, scope)
    generation.forget(taskId)
    // 生成可能回填参会人，另一个窗口也可能更换原文，分别应用成功的回读结果。
    const failures = await refreshMeetingDocument()
    if (!error.value) {
      if (failures) error.value = '纪要已生成，' + failures
      else message.value = scope ? regenerateOptions[scope].success : '纪要已就绪'
    }
  } catch (cause) { feedback(cause); if (cause instanceof ApiError && cause.code === 40905 && meeting.value?.latest_speech_job_status) audioOpened.value = true }
  finally { operation.value = '' }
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

function editDocument() {
  if (!latest.value) return
  docSource.value = newTranscript(latest.value.raw_text)
  docError.value = ''; requireConfirm.value = false; docEditor.value = true
}
async function switchDocMode(mode: TranscriptForm['mode']) {
  if (docBusy.value) return false
  if (docDirty.value && await ask({ title: '切换原文来源？', message: '切换后将放弃当前来源的未保存修改。',
    accept: '放弃并切换', cancel: '继续编辑' }) !== 'accept') return false
  docSource.value = { ...newTranscript(latest.value?.raw_text), mode }
  return true
}
async function saveDocument() {
  if (docBusy.value || !latest.value) return false
  if (!docDirty.value) { docEditor.value = false; return true }
  if (!canSaveDocument.value) return false
  docError.value = ''
  try {
    const source = docSource.value.mode === 'audio' ? docAudio.value?.draftProof()
      : validatedSource(docSource.value, limits?.value?.t1_max_chars, limits?.value?.max_doc_upload_mb)
    if (!source) return false
    operation.value = 'document'
    const confirm = saved.value || requireConfirm.value
    if (confirm && await ask({ title: '保存新版原文？', message: '已有纪要将标记为待重新生成，历史出处仍保留。',
      accept: '确认保存新版', cancel: '继续编辑' }) !== 'accept') return false
    latest.value = await replaceDocument(id, source, confirm)
    docEditor.value = false; target.value = null; clearFeedback()
    if ('speech_job_id' in source && meeting.value) meeting.value.latest_speech_job_status = 'confirmed'
    // 保留正在编辑的纪要及其原版本号，由 PATCH 继续执行并发校验。
    if (minutes.value && saved.value) minutes.value.needs_regenerate = true
    if (meeting.value?.has_minutes && !dirty.value) {
      try { acceptMinutes(await fetchMinutes()) }
      catch { error.value = '原文已保存，暂时无法刷新纪要状态，请稍后重新载入。' }
    }
    if ('speech_job_id' in source) {
      const failures = await refreshMeetingDocument()
      if (failures && !error.value) error.value = '原文已保存，' + failures
    }
    return true
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === 40908) requireConfirm.value = true
    if (docEditor.value) {
      docError.value = errorText(cause)
      if (!operation.value || (cause instanceof ApiError && cause.code === 42210)) void docInput.value?.focusInput()
    }
    else feedback(cause)
    return false
  } finally { operation.value = '' }
}
async function closeDocument() {
  if (docBusy.value) return
  if (docDirty.value) {
    const canSave = canSaveDocument.value
    const choice = canSave ? await askDraft() : await ask({ title: '放弃录音草稿？', message: '当前录音还没有可保存的校对原文。',
      accept: '放弃并关闭', cancel: '继续编辑' })
    if (choice === 'cancel') return
    if (canSave && choice === 'accept') { await saveDocument(); return }
  }
  docEditor.value = false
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

function resetLink(key?: Target) {
  if (key !== undefined && key !== target.value && key !== pendingKey && key !== active.value?.target) return
  ++selection; citedItem.value = undefined; pendingKey = null; target.value = null; active.value = null
  pane.value?.clearHighlight()
}
async function bind(key: Target) {
  resetLink()
  const turn = selection
  pendingKey = key
  if (await pane.value?.startPicking() && turn === selection && !busy.value) target.value = key
}
async function show(link: ActiveSource) {
  const next = toggleSource(active.value, link)
  resetLink()
  if (!next) return
  const turn = selection
  // 先锁定左侧，历史原文加载期间再次点击也能取消这次跳转。
  active.value = next
  if (!(await pane.value?.display(link.source.document_id, link.source)) && turn === selection) resetLink()
}
function pick(source: Source) {
  const key = target.value
  if (!draft.value || key === null || source.document_id !== minutes.value?.document_id) return
  const refs = key === 'summary' ? draft.value.summary_source_refs : draft.value.rows.find(row => row.id === key)?.source_refs
  if (!refs) { resetLink(); return }
  let index = refs.findIndex(old => sourceKey(old) === sourceKey(source))
  if (index < 0) index = refs.push(source) - 1
  void show({ target: key, index, source: refs[index] })
}
let headerRefresh: Promise<boolean> | undefined, retryHeaderFor: Minutes | undefined
function meetingSaved(value: Meeting) {
  const previous = meeting.value, base = minutes.value
  meeting.value = value
  editInfo.value = false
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
    if (!dirty.value || !draft.value) { acceptMinutes(fresh, true); return true }
    // 只有服务端恰好更新了本次会议抬头，才能把仍在编辑的草稿移到新版本。
    const expected = meetingSummary(base.summary, value)
    if (fresh.id !== base.id || fresh.summary !== expected ||
        fresh.revision_no !== base.revision_no + Number(expected !== base.summary)) {
      feedback(new ApiError(409, 40901, '已有其他人保存了新版本'))
      return false
    }
    draft.value.summary = syncSummaryHeaders(draft.value.summary, base.summary, fresh.summary)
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
  } catch (cause) { feedback(cause) }
  finally { operation.value = '' }
}
async function exportFile(format: ExportFormat) {
  if (exportDisabled.value || !minutes.value || !meeting.value) return
  if (!(await useSavedMinutes('export', dirty.value, save))) return
  exporting.value = true
  try {
    const { blob, filename } = await exportMinutes(minutes.value.id, format, meeting.value)
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob); link.download = filename
    document.body.append(link); link.click(); link.remove()
    window.setTimeout(() => URL.revokeObjectURL(link.href), 10_000)
    message.value = '已导出 ' + format.toUpperCase() + ' 文件'
  } catch (cause) { feedback(cause) }
  finally { exporting.value = false }
}
</script>

<template>
  <button class="back-link" type="button" @click="goBack(router, '/meetings')">← 返回</button>
  <p v-if="loading" class="paper empty" role="status">正在载入会议工作台…</p>
  <div v-if="error" ref="errorBanner" tabindex="-1" class="notice error" role="alert">{{ error }}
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
    <div class="work-heading">
      <div><h1>{{ meeting.title || '未命名会议' }}</h1>
        <p class="meta work-meta"><span>会议时间 · {{ meetingTime(meeting) }}</span><span>参会人 · {{ meeting.participants.join('、') || '未提及' }}</span>
          <span>模型 · {{ meetingModelLabel(minutes?.model_name || meeting.model_name) || '尚无记录' }}</span><span>最后修改时间 · {{ lastModified }}</span></p></div>
      <div class="toolbar-actions">
        <button v-if="meeting.latest_speech_job_status != null" :disabled="busy" @click="audioOpened = true">查看/重校原录音</button>
        <template v-if="tab === 'minutes'">
          <button :disabled="busy" @click="editInfo = true">编辑主题</button>
          <el-dropdown v-if="saved" trigger="click" :disabled="busy" @command="openRegenerate">
            <button :disabled="busy">{{ operation === 'generate' ? '重新生成中…' : '重新生成 ▾' }}</button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item v-for="(option, scope) in regenerateOptions" :key="scope" :command="scope">{{ option.label }}</el-dropdown-item>
            </el-dropdown-menu></template>
          </el-dropdown>
          <el-dropdown trigger="click" :disabled="exportDisabled" @command="exportFile">
            <button :disabled="exportDisabled">{{ exporting ? '导出中…' : '导出 ▾' }}</button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item v-for="format in formats" :key="format.id" :command="format.id">{{ format.label }}</el-dropdown-item>
            </el-dropdown-menu></template>
          </el-dropdown>
          <button @click="audit = 'history'">历史修改记录</button>
        </template>
      </div>
    </div>
    <div class="work-tabs meeting-tabs" aria-label="会议工作台页签"><button v-for="(label, value) in tabs" :key="value" :aria-pressed="tab === value" :disabled="busy && operation !== 'generate'" @click="switchTab(value)">{{ label }}</button></div>
    <AppDialog v-if="audioOpened" title="原录音校对" wide @cancel="closeAudio">
      <AudioProofreadPanel ref="audioPanel" :meeting-id="id" :latest="latest" :task-id="route.query.tab === 'audio' ? queueTaskId : undefined"
        @confirmed="audioConfirmed" @status="meeting.latest_speech_job_status = $event" />
    </AppDialog>
    <div v-show="tab !== 'minutes'" class="work-grid project-work-grid">
      <div class="project-work-left">
        <div v-if="allocationOpened" v-show="tab === 'projects'" class="panel-stack">
          <template v-if="saved && !minutes?.needs_regenerate">
            <p v-if="dirty" class="notice amber">项目归属使用已保存的纪要。请先保存需要归入项目的修改。</p>
            <AllocationPanel ref="allocation" :revision="minutes?.revision_no" :task-id="route.query.tab === 'projects' ? queueTaskId : undefined" :meeting-id="id" @confirmed="allocationConfirmed" />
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
    <p v-if="minutes?.last_generation_error && !minutes.needs_regenerate && !error && !message" class="notice error">{{ userErrorText(minutes.last_generation_error, 0, '上次生成未能完成，请重试') }}</p>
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
  <MeetingDialog v-if="editInfo && meeting" ref="infoDialog" :meeting="meeting" @close="editInfo = false" @saved="meetingSaved" />
  <AppDialog v-if="regenerateOpen" :title="regenerateOptions[regenerateScope].title" compact @cancel="closeRegenerate">
    <p class="dialog-message">{{ regenerateOptions[regenerateScope].description }}</p>
    <p v-if="regenerateScope === 'summary' && (submission?.patch.summary !== undefined || submission?.patch.summary_source_refs)" class="notice amber">当前未保存的摘要编辑也会被覆盖。</p>
    <p v-if="regenerateScope === 'items' && (submission?.patch.items || submission?.patch.delete_item_ids)" class="notice amber">当前未保存的事项编辑也会被覆盖。</p>
    <label class="guidance-field">补充提示（选填）
      <textarea v-model="guidance" maxlength="1000" rows="3" placeholder="例如：重点说明会议讨论的预算限制"></textarea>
    </label>
    <template #actions><button @click="closeRegenerate">取消</button>
      <button class="danger" :disabled="busy" @click="confirmRegenerate">确认重新生成</button></template>
  </AppDialog>
  <AppDialog v-if="docEditor" title="编辑原文" wide @cancel="closeDocument">
    <fieldset :disabled="docBusy">
      <TranscriptInput ref="docInput" v-model="docSource" :error="docError" :change-mode="switchDocMode" @clear="docError = ''">
        <template #audio><AudioProofreadPanel v-if="docSource.mode === 'audio'" ref="docAudio" /></template>
      </TranscriptInput>
    </fieldset>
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
