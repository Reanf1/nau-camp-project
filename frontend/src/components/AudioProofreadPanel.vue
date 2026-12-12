<script setup lang="ts">
import ProgressBar from './ProgressBar.vue'
import { newRequestId } from '../utils/requestId'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ApiError, errorText } from '../api/client'
import { getDocument } from '../api/stage1'
import { audioUrl, confirmJob, getBackgroundTask, getJob, listJobs, retryJob, uploadAudio } from '../api/stage2'
import type { Document, Minutes } from '../types/stage1'
import type { BackgroundTaskOut, SpeechOut, SpeechTurn } from '../types/stage2'
import { nextSpeakerLabel, proofState, replaceSpeakers, speakerLabels, speechLabels, timeLabel } from '../utils/audio'
import { limitsKey } from '../utils/transcript'
import { documentVersions } from '../utils/workbench'
import { taskFailure, useBackgroundTask } from '../utils/backgroundTasks'
import { ask } from '../utils/decisions'
import AudioFileInput from './AudioFileInput.vue'
import MeetingVersionReview from './MeetingVersionReview.vue'

const props = defineProps<{ meetingId?: number; latest?: Document; minutes?: Minutes | null; taskId?: number }>()
const limits = inject(limitsKey)
const tracker = useBackgroundTask('speech_transcribe', props.meetingId)
const uploading = ref(false), tracking = ref(false), historical = ref(false)
let openedTask: number | undefined
const draftMode = props.meetingId === undefined
const emit = defineEmits<{ confirmed: [document: Document]; status: [status: SpeechOut['status']]; reviewed: [document: Document, minutes: Minutes | null] }>()
const conflict = ref(false)
let versions = documentVersions(props.latest, props.minutes)
const job = ref<SpeechOut>(), finalText = ref(''), savedUncertain = ref<number[]>([]), names = ref<Record<string, string>>({})
const applied = ref<Record<string, string>>({}), detected = ref<string[]>([]), player = ref<HTMLAudioElement>(), editor = ref<HTMLTextAreaElement>()
const error = ref(''), message = ref(''), busy = ref(false), loading = ref(!draftMode), manual = ref(false)
const audioInput = ref<InstanceType<typeof AudioFileInput>>()
const file = ref<File | null>(null), duration = ref<number>(), requestId = ref(''), reading = ref(false)
let timer: number | undefined, alive = true
onBeforeUnmount(() => {
  alive = false
  window.clearTimeout(timer)
  clearSegment()
})
const retryId = ref<number>()
const count = computed(() => Array.from(finalText.value).length)
const baseline = ref('')
const signature = computed(() => JSON.stringify([finalText.value, Object.entries(names.value).filter(([, name]) => name.trim())]))
const dirty = computed(() => !!baseline.value && baseline.value !== signature.value)
const waiting = computed(() => job.value?.status === 'transcribing' || job.value?.status === 'uploaded')
const turns = computed(() => job.value?.raw_segments_json ?? [])
function sync(value: SpeechOut, document?: Document) {
  if (!alive) return
  // 同一录音再次转写失败时，只刷新状态，保留手填的校对稿和说话人。
  const keepProof = value.status === 'failed' && value.id === job.value?.id && dirty.value
  job.value = value
  if (!historical.value) emit('status', value.status)
  window.clearTimeout(timer)
  if (waiting.value) timer = window.setTimeout(load, 4000)
  if (keepProof) return
  const state = proofState(value, document)
  finalText.value = state.text
  detected.value = speakerLabels(value.raw_text ?? '', value.raw_segments_json.map(turn => turn.speaker))
  names.value = { ...Object.fromEntries(detected.value.map(label => [label, ''])), ...state.map }
  applied.value = state.map
  savedUncertain.value = state.uncertain
  manual.value = false
  baseline.value = signature.value
}
function confirmedDocument(job: SpeechOut) {
  const id = job.confirmed_document_id
  return id && props.meetingId && id !== props.latest?.id ? getDocument(props.meetingId, id) : props.latest
}

async function recoverJob(id: number) {
  try {
    sync(await getJob(id))
  } catch {
    // 保留最初的转写错误和录音编号，用户仍可重试。
  }
}

function clearFeedback() {
  error.value = ''
  message.value = ''
}

async function followTask(task: number | BackgroundTaskOut) {
  tracking.value = true
  try {
    const result = await tracker.follow(task)
    if (!result || !alive) return
    retryId.value = result.id
    // 任务快照不会随人工校对改变，重开时以当前录音及其已确认的文档为准。
    const fresh = await getJob(result.id)
    sync(fresh, await confirmedDocument(fresh))
    tracker.forget(typeof task === 'number' ? task : task.id)
  } catch (cause) {
    if (alive && retryId.value) await recoverJob(retryId.value)
    throw cause
  } finally {
    tracking.value = false
  }
}
async function load() {
  const jid = retryId.value
  loading.value = true
  error.value = ''
  try {
    const latestJob = props.meetingId !== undefined ? (await listJobs(props.meetingId))[0] : jid ? await getJob(jid) : undefined
    let latest = latestJob
    const taskId = props.taskId || tracker.pending()
    if (taskId && props.meetingId) {
      openedTask = taskId
      const receipt = await getBackgroundTask(taskId)
      if (receipt.task_type !== 'speech_transcribe' || receipt.meeting_id !== props.meetingId || !receipt.speech_job_id) {
        throw new Error('这项任务与本场录音不匹配，请从任务队列重新打开。')
      }
      if (receipt.speech_job_id !== latestJob?.id) latest = await getJob(receipt.speech_job_id)
      if (receipt.status === 'failed') error.value = taskFailure(receipt)
    }
    historical.value = !!latestJob && !!latest && latestJob.id !== latest.id
    if (!latest || (draftMode && retryId.value !== jid)) return
    const doc = await confirmedDocument(latest)
    if (taskId && (latest.status === 'uploaded' || latest.status === 'transcribing')) {
      retryId.value = latest.id
      loading.value = false
      await followTask(taskId)
      return
    }
    sync(latest, doc)
    if (taskId) tracker.forget(taskId)
  } catch (cause) {
    error.value = errorText(cause)
  } finally {
    loading.value = false
  }
}
onMounted(() => { if (!draftMode) void load() })
watch([() => props.taskId || tracker.pending(), loading, tracking, busy], ([id, reading, following, submitting]) => {
  if (props.meetingId && id && id !== openedTask && !reading && !following && !submitting && !dirty.value) {
    openedTask = id
    void load()
  }
})
async function select(value: File | null, seconds?: number) {
  window.clearTimeout(timer)
  clearSegment()
  file.value = value
  duration.value = seconds
  requestId.value = newRequestId()
  job.value = undefined
  retryId.value = undefined
  finalText.value = ''
  clearFeedback()
  if (draftMode && value) await transcribe()
}
async function transcribe() {
  if (busy.value || tracking.value) return
  busy.value = true
  uploading.value = true
  tracker.resetProgress()
  clearFeedback()
  try {
    const jid = retryId.value ?? job.value?.id
    const result = jid ? await retryJob(jid) : file.value && await uploadAudio(props.meetingId, file.value, requestId.value, duration.value)
    if (!result) return
    openedTask = props.taskId || result.id
    retryId.value = result.speech_job_id ?? undefined
    uploading.value = false
    busy.value = false
    emit('status', 'transcribing')
    await followTask(result)
  } catch (cause) {
    audioInput.value?.resetFileInput()
    const data = cause instanceof ApiError ? cause.data : null
    if (data && typeof data === 'object' && 'job_id' in data && typeof data.job_id === 'number') {
      // 即使读取任务详情失败，重试仍沿用已上传的录音。
      retryId.value = data.job_id
      await recoverJob(data.job_id)
    }
    if (cause instanceof ApiError && cause.code === 42200) {
      file.value = null
      error.value = '录音文件无法读取或已损坏，请重新选择有效的录音文件。'
      return
    }
    error.value = draftMode && cause instanceof ApiError && cause.code === 50202 && retryId.value
      ? '转写未完成，已保留录音，可重试转写。' : errorText(cause)
  } finally {
    uploading.value = false
    busy.value = false
  }
}
let segmentStopAt: number | null = null
let segmentTimer: ReturnType<typeof setInterval> | undefined
let expectedSeek: number | null = null, startingSegment = false
function clearSegment() {
  clearInterval(segmentTimer)
  segmentTimer = undefined
  segmentStopAt = expectedSeek = null
  startingSegment = false
}
async function playAt(turn: SpeechTurn) {
  const audio = player.value
  if (!audio || turn.start_ms === null) return
  clearSegment()
  expectedSeek = turn.start_ms / 1000
  segmentStopAt = turn.end_ms === null ? null : turn.end_ms / 1000
  startingSegment = audio.paused
  try {
    audio.currentTime = expectedSeek
    // 播放器的 timeupdate 间隔较长，单句核听另行计时，并在句末校准播放位置。
    if (segmentStopAt !== null) segmentTimer = setInterval(timeupdate, 15)
    await audio.play()
  } catch (cause) {
    // 用户切换片段或主动暂停会中断旧 play()，保留新片段的截止位置。
    if (cause instanceof DOMException && cause.name === 'AbortError') return
    clearSegment()
    error.value = '暂时无法播放录音，请使用播放器重试。'
  }
}
function seeking() {
  // 跳到句首也会触发 seeking；仅保留这一次程序定位，手工拖动则恢复整段播放。
  if (expectedSeek !== null && player.value && Math.abs(player.value.currentTime - expectedSeek) < 0.1) expectedSeek = null
  else clearSegment()
}
function playing() {
  if (!startingSegment) clearSegment()
  startingSegment = false
}
function timeupdate() {
  const audio = player.value
  if (audio && !audio.seeking && segmentStopAt !== null && audio.currentTime >= segmentStopAt) {
    const end = segmentStopAt
    clearSegment()
    audio.pause()
    audio.currentTime = end
  }
}
function speakerTitle(label: string) {
  const chinese = label.replace(/^speaker\s*(\d+)$/iu, '说话人 $1')
  return chinese !== label && Object.hasOwn(names.value, chinese) ? label : chinese
}
function addSpeaker() {
  names.value[nextSpeakerLabel(Object.keys(names.value))] = ''
}
function removeSpeaker(label: string) {
  if (detected.value.includes(label)) return
  finalText.value = replaceSpeakers(finalText.value, { ...applied.value, [label]: '' }, applied.value, job.value?.raw_text ?? '')
  delete applied.value[label]
  delete names.value[label]
}
function replaceNames() {
  const map = Object.fromEntries(Object.entries(names.value).filter(([, name]) => name.trim()).map(([label, name]) => [label, name.trim()]))
  if (Object.entries(map).some(([label, name]) => label !== name && Object.hasOwn(names.value, name))) {
    error.value = '请填写真实姓名，避免与其他识别出的说话人混淆。'
    return
  }
  error.value = ''
  finalText.value = replaceSpeakers(finalText.value, names.value, applied.value, job.value?.raw_text ?? '')
  applied.value = map
  return map
}
async function paste() {
  manual.value = true
  await nextTick()
  editor.value?.focus()
}
function proof() {
  if (!job.value || !finalText.value.trim()) return
  error.value = ''
  const map = replaceNames()
  if (!map) return
  if (limits?.value && count.value > limits.value.t1_max_chars) {
    error.value = '原文超过字数上限，请缩短后重试'
    return
  }
  return { final_text: finalText.value, speaker_map: map,
    uncertain_segments: finalText.value === job.value.final_text ? savedUncertain.value : [] }
}
function draftProof() {
  if (job.value?.status !== 'pending_review') return
  const body = proof()
  if (body) return { speech_job_id: job.value.id, raw_text: body.final_text, speaker_map: body.speaker_map, uncertain_segments: body.uncertain_segments }
}
function reviewed(doc: Document, minutes: Minutes | null) {
  versions = documentVersions(doc, minutes)
  conflict.value = false
  emit('reviewed', doc, minutes)
}
async function confirm() {
  if (historical.value || !props.meetingId || !job.value || busy.value || conflict.value || !finalText.value.trim()) return false
  busy.value = true
  clearFeedback()
  try {
    const body = proof()
    if (!body) return false
    let doc: Document
    try {
      doc = await confirmJob(props.meetingId, job.value.id, body, versions)
    } catch (cause) {
      if (!(cause instanceof ApiError && cause.code === 40908)) throw cause
      if (await ask({ title: '保存新版录音校对稿？', message: '当前原文已更新或已有纪要。确认后将使用这版校对稿作为新原文，旧版仍可按出处回查。', accept: '确认保存新版' }) !== 'accept') return false
      doc = await confirmJob(props.meetingId, job.value.id, { ...body, confirm_overwrite: true }, versions)
    }
    versions.expected_document_id = doc.id
    emit('confirmed', doc)
    // 父组件更新可能尚未传播；存疑标记必须从刚返回的原文恢复。
    const confirmed = { ...job.value, confirmed_document_id: doc.id, final_text: doc.raw_text, status: 'confirmed' as const, speaker_map_json: body.speaker_map }
    const saved = '校对稿已保存为原文第 ' + doc.version + ' 版'
    try {
      sync(await getJob(job.value.id), doc)
      message.value = saved + '，可进入会议纪要生成摘要。'
    } catch {
      sync(confirmed, doc)
      error.value = saved + '，但暂时无法刷新最新状态，请稍后重新查看。'
    }
    return true
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === 40901) conflict.value = true
    else error.value = errorText(cause)
    return false
  } finally {
    busy.value = false
  }
}
const ready = computed(() => !tracking.value && job.value?.status === 'pending_review' && !!finalText.value.trim())
const processing = computed(() => busy.value || reading.value || loading.value)
defineExpose({ dirty, busy: processing, ready, hasFile: computed(() => !!file.value), draftProof, save: confirm })
</script>
<template>
  <section :class="draftMode ? 'audio-draft' : 'editor-section'">
    <p v-if="historical" class="notice amber">这是该任务对应的历史录音，可在此回听及查看原文。</p>
    <p v-if="job && !draftMode" class="tag">{{ speechLabels[job.status] }}</p>
    <p v-if="message && !error" role="status" class="notice success">{{ message }}</p>
    <p v-if="loading" class="meta">正在读取录音…</p>
    <fieldset :disabled="busy || loading || tracking">
      <AudioFileInput ref="audioInput" v-if="draftMode || (!loading && !job)" @select="select" @reading="reading = $event" />
      <ProgressBar v-if="uploading || tracking || waiting" :label="uploading ? (retryId ? '正在提交转写' : '正在上传录音') : '录音转写 · ' + (tracker.progress.value || '等待转写')" :task="tracker.currentTask.value" />
      <p v-if="error" role="alert" class="field-error">{{ error }}</p>
      <button v-if="!tracking && !job && (retryId || file) && (!draftMode || error)" :disabled="reading" @click="transcribe">
        {{ retryId ? '重试转写' : '上传并转写' }}</button>
      <button v-if="error && !draftMode && !job && !file && !retryId" @click="load">重新读取录音</button>
      <template v-if="job">
        <p v-if="!draftMode" class="meta">{{ job.original_name }}</p>
        <audio ref="player" controls preload="metadata" :src="audioUrl(job.id)" @timeupdate="timeupdate"
          @seeking="seeking" @play="playing" @pause="player?.paused && clearSegment()" @ended="clearSegment" />
        <p v-if="waiting" role="status" class="notice amber">录音等待转写完成，状态将自动更新。 <button v-if="!historical" @click="transcribe">尝试转写</button></p>
        <div v-if="job.status === 'failed'" class="toolbar-actions"><span v-if="!error">转写未完成，已保留录音。</span>
          <button v-if="!historical" @click="transcribe">重试转写</button><button v-if="!draftMode && !historical" @click="paste">改为手动粘贴</button></div>
        <template v-if="!waiting && (job.status !== 'failed' || manual)">
          <details v-if="turns.length" class="proof-section"><summary class="meeting-field-title">逐段核听（{{ turns.length }}）</summary>
            <div class="proof-turns" tabindex="0" aria-label="逐段核听列表">
              <div v-for="(turn, i) in turns" :key="i" class="entry">
                <button :disabled="turn.start_ms === null" @click="playAt(turn)">{{ turn.start_ms === null ? '无时间定位' : '▶ ' + timeLabel(turn.start_ms) }}</button>
                <p class="read-content"><strong>{{ turn.speaker || '未区分说话人' }}：</strong>{{ turn.text }}</p>
              </div>
            </div>
          </details>
          <details v-if="!historical" class="proof-section"><summary class="meeting-field-title">替换说话人</summary>
            <div class="form-grid"><div v-for="(_, label) in names" :key="label" class="speaker-row">
              <label>{{ speakerTitle(label) }}<input v-model="names[label]" placeholder="填写真实姓名" maxlength="128" /></label>
              <button v-if="!detected.includes(label)" type="button" :aria-label="'删除' + label" @click="removeSpeaker(label)">删除</button>
            </div></div>
            <button type="button" @click="addSpeaker">＋ 添加说话人</button>
            <div class="speaker-apply"><button type="button" @click="replaceNames">替换到原文</button></div>
          </details>
          <label class="meeting-field-title"><span v-if="!draftMode">会议原文</span>
            <textarea ref="editor" :readonly="historical" v-model="finalText" aria-label="会议原文" rows="8" placeholder="在此校正或粘贴逐字稿" @input="error = ''"></textarea>
          </label>
          <div class="counter">{{ count.toLocaleString() }} / {{ limits?.t1_max_chars.toLocaleString() ?? '上限待同步' }} 字</div>
          <MeetingVersionReview v-if="meetingId && !historical" :key="job.confirmed_document_id ?? 0" :meeting-id="meetingId" :conflict="conflict" @loaded="reviewed" />
          <button v-if="!draftMode && !historical" class="primary" :disabled="conflict || !finalText.trim()" @click="confirm">{{ busy ? '正在处理…' : '确认校对稿' }}</button>
        </template>
      </template>
    </fieldset>
  </section>
</template>
