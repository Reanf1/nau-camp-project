<script setup lang="ts">
import { newRequestId } from '../utils/requestId'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ApiError, errorText } from '../api/client'
import { getDocument } from '../api/stage1'
import { audioUrl, confirmJob, getJob, listJobs, retryJob, uploadAudio } from '../api/stage2'
import type { Document } from '../types/stage1'
import type { SpeechOut } from '../types/stage2'
import { proofSegments, proofState, savedProofSegments, replaceSpeakers, speakerLabels, speechLabels, timeLabel } from '../utils/audio'
import { limitsKey } from '../utils/transcript'
import { ask } from '../utils/decisions'
import AudioFileInput from './AudioFileInput.vue'

const props = defineProps<{ meetingId?: number; latest?: Document }>()
const limits = inject(limitsKey)
const draftMode = props.meetingId === undefined
const emit = defineEmits<{ confirmed: [document: Document]; status: [status: SpeechOut['status']] }>()
const job = ref<SpeechOut>(), finalText = ref(''), uncertain = ref<number[]>([]), names = ref<Record<string, string>>({})
const applied = ref<Record<string, string>>({}), custom = ref(''), player = ref<HTMLAudioElement>(), editor = ref<HTMLTextAreaElement>()
const error = ref(''), message = ref(''), busy = ref(false), loading = ref(!draftMode), manual = ref(false)
const file = ref<File | null>(null), duration = ref<number>(), requestId = ref(''), reading = ref(false)
let timer: number | undefined, alive = true
onBeforeUnmount(() => { alive = false; window.clearTimeout(timer) })
const retryId = ref<number>()
const count = computed(() => Array.from(finalText.value).length)
const baseline = ref('')
const signature = computed(() => JSON.stringify([finalText.value, Object.entries(names.value).filter(([, name]) => name.trim()),
  [...uncertain.value].sort((a, b) => a - b)]))
const dirty = computed(() => !!baseline.value && baseline.value !== signature.value)
const confirmedDoc = ref<Document>()
const segments = computed(() => {
  const text = replaceSpeakers(finalText.value, names.value)
  return confirmedDoc.value && text === confirmedDoc.value.raw_text ? savedProofSegments(confirmedDoc.value) : proofSegments(text)
})
const waiting = computed(() => job.value?.status === 'transcribing' || job.value?.status === 'uploaded')
// 两个声学标签改成同一姓名时，原来两段会合为一段，任一段存疑就保留标记。
watch(segments, (next, old) => {
  if (!uncertain.value.length || next.length === old.length) return
  const marked = uncertain.value.flatMap(i => old[i] ? [old[i]] : [])
  uncertain.value = next.flatMap((s, i) => marked.some(prev => prev.first <= s.last && s.first <= prev.last) ? [i] : [])
}, { flush: 'sync' })
const turns = computed(() => job.value?.raw_segments_json ?? [])
function indices(line: number) {
  return segments.value.flatMap((s, i) => s.first <= line && line <= s.last ? [i] : [])
}
function flag(line: number, checked: boolean) {
  const marked = new Set(uncertain.value)
  indices(line).forEach(i => checked ? marked.add(i) : marked.delete(i))
  uncertain.value = [...marked]
}
function sync(value: SpeechOut, document?: Document) {
  if (!alive) return
  job.value = value
  confirmedDoc.value = document?.id === value.confirmed_document_id ? document : undefined
  const state = proofState(value, document)
  finalText.value = state.text
  const labels = speakerLabels(value.raw_text ?? '', value.raw_segments_json.map(turn => turn.speaker))
  names.value = { ...Object.fromEntries(labels.map(label => [label, ''])), ...state.map }
  applied.value = state.map; uncertain.value = state.uncertain; manual.value = false
  baseline.value = signature.value
  emit('status', value.status)
  window.clearTimeout(timer)
  if (waiting.value) timer = window.setTimeout(load, 4000)
}
async function load() {
  const jid = retryId.value
  loading.value = true; error.value = ''
  try {
    const latest = props.meetingId !== undefined ? (await listJobs(props.meetingId))[0] : jid ? await getJob(jid) : undefined
    if (latest && (!draftMode || retryId.value === jid)) {
      const did = latest.confirmed_document_id
      const doc = did && props.meetingId && did !== props.latest?.id ? await getDocument(props.meetingId, did) : props.latest
      sync(latest, doc)
    }
  } catch (cause) { error.value = errorText(cause) }
  finally { loading.value = false }
}
onMounted(() => { if (!draftMode) void load() })
async function select(value: File | null, seconds?: number) {
  window.clearTimeout(timer)
  file.value = value; duration.value = seconds; requestId.value = newRequestId()
  job.value = undefined; retryId.value = undefined; finalText.value = ''; error.value = ''; message.value = ''
  if (draftMode && value) await transcribe()
}
async function transcribe() {
  if (busy.value) return
  busy.value = true; error.value = ''; message.value = ''
  try {
    const jid = retryId.value ?? job.value?.id
    const result = jid ? await retryJob(jid) : file.value && await uploadAudio(props.meetingId, file.value, requestId.value, duration.value)
    if (result) { retryId.value = result.id; sync(result) }
  } catch (cause) {
    const data = cause instanceof ApiError ? cause.data : null
    if (data && typeof data === 'object' && 'job_id' in data && typeof data.job_id === 'number') {
      // 即使读取任务详情失败，重试仍沿用已上传的录音。
      retryId.value = data.job_id
      try { sync(await getJob(data.job_id)) } catch { /* 保留原转写错误供重试。 */ }
    }
    error.value = draftMode && cause instanceof ApiError && cause.code === 50202 && retryId.value
      ? '转写未完成，已保留录音，可重试转写。' : errorText(cause)
  } finally { busy.value = false }
}
async function playAt(ms: number | null) {
  if (ms === null || !player.value) return
  try { player.value.currentTime = ms / 1000; await player.value.play() }
  catch { error.value = '暂时无法播放录音，请使用播放器重试。' }
}
function addLabel() {
  const label = custom.value.trim()
  if (!label) return
  if (!Object.hasOwn(names.value, label)) names.value = { ...names.value, [label]: '' }
  custom.value = ''
}
function replaceNames() {
  // 再次调整已替换的姓名时，也识别上一次写入的行首署名。
  const map = Object.fromEntries(Object.entries(names.value).filter(([, name]) => name.trim()).map(([label, name]) => [label, name.trim()]))
  if (Object.entries(map).some(([label, name]) => label !== name && Object.hasOwn(map, name) && map[name] !== name)) {
    error.value = '请使用真实姓名，避免将一个说话人替换为另一个正在替换的标签。'
    return
  }
  const replacements = { ...map }
  for (const [label, old] of Object.entries(applied.value)) if (old && old !== map[label]) replacements[old] = map[label] || label
  finalText.value = replaceSpeakers(finalText.value, replacements)
  applied.value = map
  return map
}
async function paste() { manual.value = true; await nextTick(); editor.value?.focus() }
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
    uncertain_segments: uncertain.value.filter(i => i < segments.value.length).sort((a, b) => a - b) }
}
function draftProof() {
  if (job.value?.status !== 'pending_review') return
  const body = proof()
  if (body) return { speech_job_id: job.value.id, raw_text: body.final_text, speaker_map: body.speaker_map, uncertain_segments: body.uncertain_segments }
}
async function confirm() {
  if (!props.meetingId || !job.value || busy.value || !finalText.value.trim()) return false
  busy.value = true; error.value = ''; message.value = ''
  try {
    const body = proof()
    if (!body) return false
    let doc: Document
    try { doc = await confirmJob(props.meetingId, job.value.id, body) }
    catch (cause) {
      if (!(cause instanceof ApiError && cause.code === 40908)) throw cause
      if (await ask({ title: '保存新版录音校对稿？', message: '当前原文已更新或已有纪要。确认后将使用这版校对稿作为新原文，旧版仍可按出处回查。', accept: '确认保存新版' }) !== 'accept') return false
      doc = await confirmJob(props.meetingId, job.value.id, { ...body, confirm_overwrite: true })
    }
    emit('confirmed', doc)
    // 父组件更新可能尚未传播；存疑标记必须从刚返回的原文恢复。
    const confirmed = { ...job.value, confirmed_document_id: doc.id, final_text: doc.raw_text, status: 'confirmed' as const, speaker_map_json: body.speaker_map }
    try { sync(await getJob(job.value.id), doc) }
    catch { sync(confirmed, doc); error.value = '校对稿已保存，暂时无法读取转写任务的最新状态。' }
    message.value = '校对稿已保存为原文第 ' + doc.version + ' 版，可进入会议纪要生成摘要。'
    return true
  } catch (cause) { error.value = errorText(cause); return false }
  finally { busy.value = false }
}
const ready = computed(() => job.value?.status === 'pending_review' && !!finalText.value.trim())
const processing = computed(() => busy.value || reading.value || loading.value)
defineExpose({ dirty, busy: processing, ready, hasFile: computed(() => !!file.value), draftProof, save: confirm })
</script>
<template>
  <section :class="draftMode ? 'audio-draft' : 'editor-section'">
    <p v-if="job && !draftMode" class="tag">{{ speechLabels[job.status] }}</p>
    <p v-if="message" role="status" class="notice success">{{ message }}</p>
    <p v-if="loading" class="meta">正在读取录音…</p>
    <fieldset :disabled="busy || loading">
      <AudioFileInput v-if="draftMode || (!loading && !job)" @select="select" @reading="reading = $event" />
      <p v-if="busy && draftMode" class="meta" role="status">正在上传并转写录音…</p>
      <p v-if="error" role="alert" class="field-error">{{ error }}</p>
      <button v-if="!job && (retryId || file) && (!draftMode || error)" :disabled="reading" @click="transcribe">
        {{ retryId ? '重试转写' : '上传并转写' }}</button>
      <button v-if="error && !draftMode && !job && !file && !retryId" @click="load">重新读取录音</button>
      <template v-if="job">
        <p v-if="!draftMode" class="meta">{{ job.original_name }}</p>
        <audio ref="player" controls preload="metadata" :src="audioUrl(job.id)" />
        <p v-if="waiting" role="status" class="notice amber">录音等待转写完成，状态将自动更新。 <button @click="transcribe">尝试转写</button></p>
        <div v-if="job.status === 'failed'" class="toolbar-actions"><span v-if="!error">转写未完成，已保留录音。</span>
          <button @click="transcribe">重试转写</button><button v-if="!draftMode" @click="paste">改为手动粘贴</button></div>
        <template v-if="!waiting && (job.status !== 'failed' || manual)">
          <details v-if="turns.length"><summary>逐段核听（{{ turns.length }}）</summary>
            <div v-for="(turn, i) in turns" :key="i" class="entry">
              <div class="section-head">
                <button :disabled="turn.start_ms === null" @click="playAt(turn.start_ms)">{{ turn.start_ms === null ? '无时间定位' : '▶ ' + timeLabel(turn.start_ms) }}</button>
                <label class="check"><input type="checkbox" :disabled="!indices(i).length" :checked="indices(i).some(n => uncertain.includes(n))"
                  @change="flag(i, ($event.target as HTMLInputElement).checked)" />听不清/不确定</label>
              </div>
              <p class="read-content"><strong>{{ turn.speaker || '未区分说话人' }}：</strong>{{ turn.text }}</p>
            </div>
          </details>
          <h3 class="subheading">替换说话人</h3>
          <div class="form-grid"><label v-for="(_, label) in names" :key="label">{{ label }}
            <input v-model="names[label]" placeholder="填写真实姓名" maxlength="128" /></label></div>
          <div class="toolbar-actions"><input v-model="custom" class="short-input" aria-label="自定义说话人标签" placeholder="自定义说话人标签" maxlength="128" />
            <button @click="addLabel">添加标签</button><button @click="replaceNames">批量替换姓名</button></div>
          <label>会议原文<textarea ref="editor" v-model="finalText" rows="8" placeholder="在此校正或粘贴逐字稿" @input="error = ''"></textarea></label>
          <div class="counter">{{ count.toLocaleString() }} / {{ limits?.t1_max_chars.toLocaleString() ?? '上限待同步' }} 字</div>
          <details v-if="segments.length"><summary>按最终校对稿核对存疑段落（{{ uncertain.length }}）</summary>
            <label v-for="(segment, n) in segments" :key="n" class="check"><input v-model="uncertain" type="checkbox" :value="n" />
              第 {{ n + 1 }} 段 · {{ segment.text }}</label></details>
          <button v-if="!draftMode" class="primary" :disabled="!finalText.trim()" @click="confirm">{{ busy ? '正在处理…' : '确认校对稿' }}</button>
        </template>
      </template>
    </fieldset>
  </section>
</template>
