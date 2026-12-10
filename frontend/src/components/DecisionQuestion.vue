<script setup lang="ts">
import ProgressBar from './ProgressBar.vue'
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiError } from '../api/client'
import { askDecision, getDecision, getDecisionProgress, uploadQuestion } from '../api/stage3'
import type { AskDecision, DecisionAnswerOut, DecisionProgress, QuestionAudioOut } from '../types/stage3'
import { analysisStages, canAnalyze, capabilitiesKey, topicError } from '../utils/topic'
import { newRequestId } from '../utils/requestId'
import { validateAudio, audioDuration } from '../utils/audio'
import { useDraftGuard } from '../utils/draftGuard'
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
const signature = computed(() => JSON.stringify([question.value, job.value ?? null, filename.value]))
const dirty = computed(() => uploading.value || signature.value !== draftSaved.value)
const uploadDisabled = computed(() => busy.value || uploading.value || !caps?.value?.asr.available)
function storeDraft() {
  sessionStorage.setItem(scope, signature.value)
  draftSaved.value = signature.value
  return Promise.resolve(true)
}
useDraftGuard(dirty, uploading, storeDraft)
onBeforeUnmount(() => {
  alive = false
  selection++
})
onMounted(() => {
  const draft = sessionStorage.getItem(scope),
    task = sessionStorage.getItem(scope + ':request')
  if (draft) {
    const [savedQuestion, savedJob, savedName] = JSON.parse(draft)
    question.value = savedQuestion
    job.value = savedJob ?? undefined
    filename.value = savedName
    draftSaved.value = signature.value
  }
  if (task) {
    const { submittedDraft, ...request } = JSON.parse(task) as AskDecision & { submittedDraft?: string }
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
async function attach(event: Event) {
  if (uploadDisabled.value || !caps?.value) return
  const f = (event.target as HTMLInputElement).files?.[0]
  if (!f) return
  const n = ++selection
  const initial = question.value
  uploading.value = true
  error.value = ''
  alternate.value = undefined
  try {
    validateAudio(f, caps.value.limits)
    validateAudio(f, caps.value.limits, await audioDuration(f))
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
  sessionStorage.removeItem(scope + ':request')
  pending.value = undefined
}
async function run(resume = false, restoredDraft?: string) {
  if (busy.value || (!resume && ((!stale.value && !canAnalyze(props.count)) || !question.value.trim()))) return
  if (uploading.value || alternate.value) cancelUpload()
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
    sessionStorage.setItem(scope + ':request', JSON.stringify({ ...body, submittedDraft }))
    let progress: DecisionProgress | undefined
    if (resume || old?.request_id === body.request_id) {
      try {
        progress = await getDecisionProgress(props.topicId, body.request_id)
      } catch (e) {
        if (!(e instanceof ApiError && e.code === 40401)) throw e
      }
    }
    if (!progress) {
      try {
        progress = await askDecision(props.topicId, body)
      } catch (e) {
        if (!(e instanceof ApiError && e.code === 40902)) throw e
      }
    }
    while (alive) {
      progress ??= await getDecisionProgress(props.topicId, body.request_id)
      if (!alive) return
      phase.value = progress.stage === 'succeeded' ? 'verifying' : progress.stage
      if (progress.status === 'failed')
        throw new ApiError(400, progress.error_code ?? 0, progress.error_message || '分析未完成。')
      if (progress.status === 'succeeded' && progress.answer_id) {
        const answer = await getDecision(progress.answer_id)
        if (!alive) return
        phase.value = 'succeeded'
        emit('answer', answer)
        forgetRequest()
        // 只移除本次提交的副本；核对期间可以编辑或另存下一条问题。
        if (sessionStorage.getItem(scope) === submittedDraft) {
          sessionStorage.removeItem(scope)
          draftSaved.value = emptyDraft
        }
        if (signature.value === submittedDraft) {
          clearAudio()
          question.value = ''
        }
        return
      }
      await new Promise((resolve) => setTimeout(resolve, 1100))
      progress = undefined
    }
  } catch (e) {
    if (!alive) return
    const outdated = e instanceof ApiError && e.code === 40904
    stale.value = refreshingMaterials || outdated
    // 传输中断保留编号，重试同一问题不会重复发起分析；终态失败重新编号。
    if (
      !(e instanceof ApiError) ||
      (e.httpStatus > 0 && e.httpStatus < 500) ||
      (e instanceof ApiError && e.code === 50401)
    )
      forgetRequest()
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
        :disabled="busy || !canAnalyze(count) || !question.trim() || !caps?.llm.available"
        @click="run()"
      >
        {{ busy ? '正在分析…' : '开始分析' }}
      </button>
      <button :disabled="uploadDisabled" @click="audioFile?.click()">
        {{ uploading ? '正在转写…' : '上传音频提问' }}
      </button>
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
    <p v-if="count < 3" class="meta">添加至少 3 份材料即可开始分析。</p>
    <p v-else-if="caps && !caps.llm.available" class="meta">分析服务暂不可用，可先整理材料。</p>
    <ProgressBar v-if="uploading" label="正在上传并转写问题录音" />
    <ProgressBar v-if="busy || (phase === 'succeeded' && !question.trim() && !uploading)" :key="progressId" :label="stage" :stage="phase" />
    <p v-if="error" class="notice error" role="alert">
      {{ error }} <button v-if="stale" :disabled="busy" @click="run()">刷新材料并重新分析</button>
    </p>
  </div>
</template>
