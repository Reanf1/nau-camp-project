<script setup lang="ts">
import { newRequestId } from '../utils/requestId'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ApiError, errorText } from '../api/client'
import { getDocument } from '../api/stage1'
import { audioUrl, confirmJob, getJob, listJobs, retryJob, uploadAudio } from '../api/stage2'
import type { Document } from '../types/stage1'
import type { SpeechOut } from '../types/stage2'
import { proofSegments, proofState, savedProofSegments, replaceSpeakers, speakerLabels, speechLabels, timeLabel } from '../utils/audio'
import { ask } from '../utils/decisions'
import AudioFileInput from './AudioFileInput.vue'

const props = defineProps<{ meetingId: number; latest?: Document }>()
const emit = defineEmits<{ confirmed: [document: Document]; status: [status: SpeechOut['status']] }>()
const job = ref<SpeechOut>(), finalText = ref(''), uncertain = ref<number[]>([]), names = ref<Record<string, string>>({})
const applied = ref<Record<string, string>>({}), custom = ref(''), player = ref<HTMLAudioElement>(), editor = ref<HTMLTextAreaElement>()
const error = ref(''), message = ref(''), busy = ref(false), loading = ref(true), manual = ref(false)
const file = ref<File | null>(null), duration = ref<number>(), requestId = ref(''), reading = ref(false)
let timer: number | undefined, alive = true
onBeforeUnmount(() => { alive = false; window.clearTimeout(timer) })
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
  loading.value = true; error.value = ''
  try {
    const [latest] = await listJobs(props.meetingId)
    if (latest) {
      const did = latest.confirmed_document_id
      const doc = did && did !== props.latest?.id ? await getDocument(props.meetingId, did) : props.latest
      sync(latest, doc)
    }
  } catch (cause) { error.value = errorText(cause) }
  finally { loading.value = false }
}
onMounted(load)
function select(value: File | null, seconds?: number) { file.value = value; duration.value = seconds; requestId.value = newRequestId() }
async function transcribe() {
  busy.value = true; error.value = ''; message.value = ''
  try {
    if (job.value) sync(await retryJob(job.value.id))
    else if (file.value) sync(await uploadAudio(props.meetingId, file.value, requestId.value, duration.value))
  } catch (cause) {
    const data = cause instanceof ApiError ? cause.data : null
    if (data && typeof data === 'object' && 'job_id' in data && typeof data.job_id === 'number') {
      try { sync(await getJob(data.job_id)) } catch { await load() }
    }
    error.value = errorText(cause)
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
async function confirm() {
  if (!job.value || busy.value || !finalText.value.trim()) return false
  busy.value = true; error.value = ''; message.value = ''
  try {
    const map = replaceNames()
    if (!map) return false
    const body = { final_text: finalText.value, speaker_map: map,
      uncertain_segments: uncertain.value.filter(i => i < segments.value.length).sort((a, b) => a - b) }
    let doc: Document
    try { doc = await confirmJob(props.meetingId, job.value.id, body) }
    catch (cause) {
      if (!(cause instanceof ApiError && cause.code === 40908)) throw cause
      if (await ask({ title: '保存新版录音校对稿？', message: '当前原文已更新或已有纪要。确认后将使用这版校对稿作为新原文，旧版仍可按出处回查。', accept: '确认保存新版' }) !== 'accept') return false
      doc = await confirmJob(props.meetingId, job.value.id, { ...body, confirm_overwrite: true })
    }
    emit('confirmed', doc)
    // 父组件更新可能尚未传播；存疑标记必须从刚返回的原文恢复。
    const confirmed = { ...job.value, confirmed_document_id: doc.id, final_text: doc.raw_text, status: 'confirmed' as const, speaker_map_json: map }
    try { sync(await getJob(job.value.id), doc) }
    catch { sync(confirmed, doc); error.value = '校对稿已保存，暂时无法读取转写任务的最新状态。' }
    message.value = '校对稿已保存为原文第 ' + doc.version + ' 版，可进入会议纪要生成摘要。'
    return true
  } catch (cause) { error.value = errorText(cause); return false }
  finally { busy.value = false }
}
defineExpose({ dirty, busy, save: confirm })
</script>
<template>
  <section class="paper editor-section">
    <div class="section-head"><h2>录音校对</h2><span v-if="job" class="tag">{{ speechLabels[job.status] }}</span></div>
    <p v-if="error" role="alert" class="notice error">{{ error }} <button :disabled="busy" @click="load">重新读取录音</button></p>
    <p v-if="message" role="status" class="notice success">{{ message }}</p>
    <p v-if="loading" class="meta">正在读取录音…</p>
    <fieldset v-else :disabled="busy">
      <template v-if="!job">
        <p class="meta">这场会议还没有录音。</p>
        <AudioFileInput @select="select" @reading="reading = $event" />
        <button class="primary" :disabled="!file || reading" @click="transcribe">{{ busy ? '正在上传并转写…' : '上传并转写' }}</button>
      </template>
      <template v-else>
        <p class="meta">{{ job.original_name }}</p>
        <audio ref="player" controls preload="metadata" :src="audioUrl(job.id)" />
        <p v-if="waiting" role="status" class="notice amber">录音等待转写完成，状态将自动更新。 <button @click="transcribe">尝试转写</button></p>
        <p v-if="job.status === 'failed'" class="notice amber">转写未完成，已保留录音。
          <button @click="transcribe">重试转写</button><button @click="paste">改为手动粘贴</button></p>
        <template v-if="!waiting && (job.status !== 'failed' || manual)">
          <p class="notice amber">重点核对否定词、数字与单位、专有名词，并留意漏句和说话人分错的情况。</p>
          <div v-for="(turn, i) in turns" :key="i" class="entry">
            <div class="section-head">
              <button :disabled="turn.start_ms === null" @click="playAt(turn.start_ms)">{{ turn.start_ms === null ? '无时间定位' : '▶ ' + timeLabel(turn.start_ms) }}</button>
              <label class="check"><input type="checkbox" :disabled="!indices(i).length" :checked="indices(i).some(n => uncertain.includes(n))"
                @change="flag(i, ($event.target as HTMLInputElement).checked)" />听不清/不确定</label>
            </div>
            <p class="read-content"><strong>{{ turn.speaker || '未区分说话人' }}：</strong>{{ turn.text }}</p>
          </div>
          <h3 class="subheading">说话人姓名</h3>
          <div class="form-grid"><label v-for="(_, label) in names" :key="label">{{ label }}
            <input v-model="names[label]" placeholder="填写真实姓名" maxlength="128" /></label></div>
          <div class="toolbar-actions"><input v-model="custom" class="short-input" aria-label="自定义说话人标签" placeholder="自定义说话人标签" maxlength="128" />
            <button @click="addLabel">添加标签</button><button @click="replaceNames">批量替换姓名</button></div>
          <label>最终校对稿<textarea ref="editor" v-model="finalText" rows="8" placeholder="在此校正或粘贴逐字稿"></textarea></label>
          <details v-if="segments.length"><summary>按最终校对稿核对存疑段落（{{ uncertain.length }}）</summary>
            <label v-for="(segment, n) in segments" :key="n" class="check"><input v-model="uncertain" type="checkbox" :value="n" />
              第 {{ n + 1 }} 段 · {{ segment.text }}</label></details>
          <button class="primary" :disabled="!finalText.trim()" @click="confirm">{{ busy ? '正在处理…' : '确认校对稿' }}</button>
        </template>
      </template>
    </fieldset>
  </section>
</template>
