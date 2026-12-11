<script setup lang="ts">
import ProgressBar from './ProgressBar.vue'
import { computed, inject, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { ApiError } from '../api/client'
import { askDecision, getDecision, getDecisionProgress, uploadQuestion } from '../api/stage3'
import type { AskDecision, DecisionAnswerOut, DecisionProgress, QuestionAudioOut } from '../types/stage3'
import { analysisStages, canAnalyze, capabilitiesKey, topicError } from '../utils/topic'
import { newRequestId } from '../utils/requestId'
import { validateAudio, audioDuration } from '../utils/audio'
import { useDraftGuard } from '../utils/draftGuard'
import { useVoiceInput } from '../utils/voiceInput'
import { safeSessionGet, safeSessionSet, safeSessionRemove, safeSessionJson } from '../utils/storage'
import { pcmBytesPerSecond, questionWav } from '../utils/wav'
const props = defineProps<{ topicId: number; count: number; refresh: () => Promise<void> }>()
const emit = defineEmits<{ answer: [value: DecisionAnswerOut] }>()
const emptyDraft = JSON.stringify(['', null, ''])
const caps = inject(capabilitiesKey),
  question = ref(''),
  job = ref<number>(),
  filename = ref(''),
  draftSaved = ref(emptyDraft)
const audioFile = ref<HTMLInputElement>(),
  uploading = ref(false),
  busy = ref(false),
  progressId = ref(''),
  phase = ref<DecisionProgress['stage']>('preparing'),
  stage = computed(() => analysisStages[phase.value]),
  error = ref(''),
  stale = ref(false)
const alternate = ref<{ result: QuestionAudioOut; filename: string }>()
const scope = 'topic-question:' + props.topicId,
  pending = ref<AskDecision>()
let alive = true,
  selection = 0
const capture = shallowRef<AudioContext>(), recordedSeconds = ref(0)
let frames: ArrayBuffer[] = [], recordedBytes = 0
const microphone = useVoiceInput({
  frame(pcm) {
    const limits = caps?.value?.limits
    const next = recordedBytes + pcm.byteLength
    if (limits && (next + 44 > limits.max_audio_upload_mb * 1024 ** 2 || next / pcmBytesPerSecond > limits.max_audio_duration_seconds)) {
      cancelRecording()
      error.value = '录音超过本次可转写的上限，请缩短问题后重新录音。'
      return false
    }
    frames.push(pcm)
    recordedBytes = next
    recordedSeconds.value = Math.floor(next / pcmBytesPerSecond)
    return true
  },
  commit() {
    // 音频线程发回结束回执时，最后一段不足 40 毫秒的语音也已收到。
    const duration = recordedBytes / pcmBytesPerSecond
    const file = duration >= 0.3 ? questionWav(frames) : undefined
    cancelRecording()
    if (file) void transcribe(file, duration)
    else error.value = '录音太短，请重新录音并说完问题后再结束。'
  },
  unavailable: microphoneUnavailable
})
const { recording, committing } = microphone
defineExpose({ recording })
const audioInUse = computed(() => !!capture.value || uploading.value)
const signature = computed(() => JSON.stringify([question.value, job.value ?? null, filename.value]))
const dirty = computed(() => audioInUse.value || signature.value !== draftSaved.value)
const uploadDisabled = computed(() => busy.value || audioInUse.value || !caps?.value?.asr.available)
async function storeDraft() {
  if (!safeSessionSet(scope, signature.value)) return false
  draftSaved.value = signature.value
  return true
}
useDraftGuard(dirty, audioInUse, async () => {
  if (await storeDraft()) return true
  error.value = '浏览器未能保存问题草稿，请复制文字或继续编辑。'
  return false
})
onBeforeUnmount(() => {
  alive = false
  selection++
  cancelRecording()
})
onMounted(() => {
  const draft = safeSessionJson(scope, (v): v is [string, number | null, string] =>
    Array.isArray(v) && typeof v[0] === 'string' && (v[1] === null || Number.isSafeInteger(v[1])) && typeof v[2] === 'string')
  const task = safeSessionJson(scope + ':request', (v): v is AskDecision & { submittedDraft?: string } =>
    !!v && typeof v === 'object' && 'request_id' in v && typeof v.request_id === 'string' && !!v.request_id &&
    'question_text' in v && typeof v.question_text === 'string' &&
    (!('speech_job_id' in v) || v.speech_job_id === null || Number.isSafeInteger(v.speech_job_id)) &&
    (!('submittedDraft' in v) || typeof v.submittedDraft === 'string'))
  if (draft) {
    const [savedQuestion, savedJob, savedName] = draft
    question.value = savedQuestion
    job.value = savedJob ?? undefined
    filename.value = savedName
    draftSaved.value = signature.value
  }
  if (task) {
    const { submittedDraft, ...request } = task
    pending.value = request
    // 只恢复已提交的问题，另存的下一条草稿仍留在输入框。
    void run(true, submittedDraft)
  }
})
function cancelUpload() {
  selection++
  uploading.value = false
  alternate.value = undefined
  if (audioFile.value) audioFile.value.value = ''
}
function clearAudio() {
  cancelUpload()
  job.value = undefined
  filename.value = ''
}
function adoptAudio(result: QuestionAudioOut, name: string) {
  question.value = result.raw_text
  job.value = result.job_id
  filename.value = name
  alternate.value = undefined
}
function cancelRecording() {
  microphone.close()
  if (capture.value) void capture.value.close().catch(() => {})
  capture.value = undefined
  frames = []
  recordedBytes = 0
  recordedSeconds.value = 0
}
function microphoneUnavailable() {
  cancelRecording()
  const { origin, port } = window.location
  const address = window.isSecureContext === false ? 'http://localhost' + (port ? ':' + port : '') : origin
  error.value = '请在本机 ' + address + ' 允许麦克风权限，或改用打字 / 上传音频提问。'
}
async function startRecording() {
  if (uploadDisabled.value) return
  error.value = ''
  if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === 'undefined') return microphoneUnavailable()
  let ctx: AudioContext | undefined
  try {
    ctx = new AudioContext()
    capture.value = ctx
    await Promise.all([ctx.resume(), microphone.open(ctx, 'manual')])
    // 授权可能晚于取消、离页或下一次录音，只启动当前设备。
    if (capture.value === ctx && microphone.micReady.value) microphone.toggle()
  } catch {
    if (capture.value === ctx) microphoneUnavailable()
  }
}
function attach(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (file) return transcribe(file)
}
async function transcribe(f: File, duration?: number) {
  if (uploadDisabled.value || !caps?.value) return
  const n = ++selection
  const initial = question.value
  uploading.value = true
  error.value = ''
  alternate.value = undefined
  try {
    validateAudio(f, caps.value.limits)
    validateAudio(f, caps.value.limits, duration ?? await audioDuration(f))
    if (n !== selection) return
    const out = await uploadQuestion(props.topicId, f, newRequestId())
    if (n !== selection) return
    if (question.value !== initial) alternate.value = { result: out, filename: f.name }
    else adoptAudio(out, f.name)
  } catch (e) {
    if (n === selection) error.value = topicError(e)
  } finally {
    if (n === selection) {
      uploading.value = false
      if (audioFile.value) audioFile.value.value = ''
    }
  }
}
function forgetRequest() {
  safeSessionRemove(scope + ':request')
  pending.value = undefined
}
async function startOrResume(body: AskDecision, existing: boolean) {
  if (existing) {
    try {
      return await getDecisionProgress(props.topicId, body.request_id)
    } catch (e) {
      if (!(e instanceof ApiError && e.code === 40401)) throw e
    }
  }
  try {
    return await askDecision(props.topicId, body)
  } catch (e) {
    // 同一请求已在处理，继续查询进度。
    if (!(e instanceof ApiError && e.code === 40902)) throw e
  }
}

function finishDecision(answer: DecisionAnswerOut, submittedDraft?: string) {
  phase.value = 'succeeded'
  emit('answer', answer)
  forgetRequest()
  // 只清除本次提交的副本，保留等待期间另行编辑或保存的问题。
  if (safeSessionGet(scope) === submittedDraft) {
    safeSessionRemove(scope)
    draftSaved.value = emptyDraft
  }
  if (signature.value === submittedDraft) {
    clearAudio()
    question.value = ''
  }
}

async function followDecision(id: string, progress: DecisionProgress | undefined, submittedDraft?: string) {
  while (alive) {
    progress ??= await getDecisionProgress(props.topicId, id)
    if (!alive) return
    phase.value = progress.stage === 'succeeded' ? 'verifying' : progress.stage
    if (progress.status === 'failed') {
      throw new ApiError(400, progress.error_code ?? 0, progress.error_message || '分析未完成。')
    }
    if (progress.status === 'succeeded' && progress.answer_id) {
      const answer = await getDecision(progress.answer_id)
      if (alive) finishDecision(answer, submittedDraft)
      return
    }
    await new Promise(resolve => setTimeout(resolve, 1100))
    progress = undefined
  }
}

async function run(resume = false, restoredDraft?: string) {
  if (busy.value || audioInUse.value) return
  if (!resume && (!question.value.trim() || (!stale.value && !canAnalyze(props.count)))) return
  if (alternate.value) cancelUpload()
  busy.value = true
  error.value = ''
  phase.value = 'preparing'
  const old = pending.value
  const sameQuestion = old && old.question_text === question.value.trim() && old.speech_job_id === job.value
  const body = old && (resume || sameQuestion) ? old : {
    request_id: newRequestId(), question_text: question.value.trim(), speech_job_id: job.value
  }
  progressId.value = body.request_id
  const submittedDraft = restoredDraft ?? (!resume || sameQuestion ? signature.value : undefined)
  let refreshingMaterials = stale.value
  try {
    pending.value = body
    if (!resume) await storeDraft()
    if (stale.value) {
      await props.refresh()
      if (!canAnalyze(props.count)) throw new Error('请先准备 3 至 5 份有效材料。')
      refreshingMaterials = false
    }
    stale.value = false
    safeSessionSet(scope + ':request', JSON.stringify({ ...body, submittedDraft }))
    const progress = await startOrResume(body, resume || old?.request_id === body.request_id)
    await followDecision(body.request_id, progress, submittedDraft)
  } catch (e) {
    if (!alive) return
    const outdated = e instanceof ApiError && e.code === 40904
    stale.value = refreshingMaterials || outdated
    // 传输中断保留编号，重试同一问题不会重复发起分析；终态失败重新编号。
    if (!(e instanceof ApiError) || (e.httpStatus > 0 && e.httpStatus < 500) || e.code === 50401) {
      forgetRequest()
    }
    error.value = outdated ? '分析期间材料已更新，请读取新版本后重新分析。' : topicError(e)
  } finally {
    if (alive) busy.value = false
  }
}
</script>
<template>
  <div class="topic-flow">
    <label
      >决策问题<textarea
        v-model="question"
        @input="busy && job && job === pending?.speech_job_id && clearAudio()"
        rows="3"
        placeholder="例如：依据当前排期和资源，是否具备上线条件？"
      />
    </label>
    <p v-if="filename" class="meta">
      {{ filename }} · 可修改识别文字后再点击开始分析。
      <button :disabled="busy" @click="clearAudio">清除语音附件</button>
    </p>
    <p v-if="alternate" class="notice amber">
      已保留手填问题。录音识别为「{{ alternate.result.raw_text }}」。
      <button @click="adoptAudio(alternate.result, alternate.filename)">采用识别文字</button>
    </p>
    <div class="toolbar-actions">
      <button
        class="primary"
        :disabled="busy || audioInUse || !canAnalyze(count) || !question.trim() || !caps?.llm.available"
        @click="run()"
      >
        {{ busy ? '正在分析…' : '开始分析' }}
      </button>
      <button :disabled="uploadDisabled" @click="audioFile?.click()">
        {{ uploading ? '正在转写…' : '上传音频提问' }}
      </button>
      <button type="button" :disabled="capture ? !recording : uploadDisabled" @click="capture ? microphone.toggle() : startRecording()">
        {{ capture ? '结束录音并转文字' : '按键录音提问' }}
      </button>
      <button v-if="capture" type="button" @click="cancelRecording">取消录音</button>
      <button v-if="uploading" @click="cancelUpload">取消语音提问</button>
      <input
        ref="audioFile"
        hidden
        type="file"
        :disabled="uploadDisabled"
        aria-label="上传问题录音"
        :accept="caps?.limits.audio_formats.map((f) => '.' + f).join(',')"
        @change="attach"
      />
    </div>
    <p v-if="recording" class="meta" role="status">正在录音 · {{ recordedSeconds }} 秒</p>
    <p v-else-if="capture" class="meta" role="status">{{ committing ? '正在结束录音…' : '正在打开麦克风…' }}</p>
    <p v-if="count < 3" class="meta">添加至少 3 份材料即可开始分析。</p>
    <p v-else-if="caps && !caps.llm.available" class="meta">分析服务暂不可用，可先整理材料。</p>
    <ProgressBar v-if="uploading" label="正在上传并转写问题录音" />
    <ProgressBar v-if="busy || (phase === 'succeeded' && !question.trim() && !audioInUse)" :key="progressId" :label="stage" :stage="phase" />
    <p v-if="error" class="notice error" role="alert">
      {{ error }} <button v-if="stale" :disabled="busy || audioInUse" @click="run()">刷新材料并重新分析</button>
    </p>
  </div>
</template>
