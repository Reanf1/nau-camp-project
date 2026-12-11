<script setup lang="ts">
import ProgressBar from './ProgressBar.vue'
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { realtimeUrl } from '../api/stage3'
import type { ClientVoiceEvent, DecisionAnswerOut, ServerVoiceEvent, TurnMode } from '../types/stage3'
import { canAnalyze, capabilitiesKey, topicError } from '../utils/topic'
import { useDraftGuard } from '../utils/draftGuard'
import { pcmBase64, quietFrame, VoicePlayback } from '../utils/voiceAudio'
import { safeSessionGet, safeSessionSet, safeSessionRemove } from '../utils/storage'
import { useVoiceInput } from '../utils/voiceInput'
import AppSelect from './AppSelect.vue'

const props = withDefaults(defineProps<{ topicId: number; count?: number }>(), { count: 0 })
const emit = defineEmits<{ answer: [value: DecisionAnswerOut] }>()
const caps = inject(capabilitiesKey),
  ready = ref(false),
  connected = ref(false),
  status = ref('未连接')
const mode = ref<TurnMode>('server_vad'),
  silence = ref(800),
  typed = ref(''),
  error = ref(''),
  micHint = ref('')
type Caption = { id: number; role: string; text: string }
const captions = ref<Caption[]>([]),
  events = ref<string[]>([]),
  speaking = ref(false)
const configuring = ref(false), audioStarted = ref(false)
const textKey = 'realtime-draft:' + props.topicId,
  savedText = ref('')
onMounted(() => {
  savedText.value = typed.value = safeSessionGet(textKey) ?? ''
})
useDraftGuard(
  computed(() => typed.value !== savedText.value),
  computed(() => false),
  async () => {
    if (!safeSessionSet(textKey, typed.value)) {
      error.value = '浏览器未能保存文字草稿，请复制文字或继续编辑。'
      return false
    }
    savedText.value = typed.value
    return true
  }
)
const modes = [
  { value: 'server_vad', label: '声学静音判停' },
  { value: 'smart_turn', label: '智能语义判停' },
  { value: 'manual', label: '手动按键发送' }
] as const
const pauses = [600, 800, 1200, 1500, 2000].map((value) => ({ value, label: value + ' 毫秒' }))
const { protocol, port } = window.location
const localAddress = (protocol === 'https:' ? 'https' : 'http') + '://localhost' + (port ? ':' + port : '')
const fallback = '请在本机 ' + localAddress + ' 允许麦克风权限使用实时语音，或改用打字 / 上传音频提问。'
const disconnectedDraftHint = '实时连接已断开，输入内容已保留，请重连后再发送。'
const micAvailable = computed(() => typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getUserMedia)
let socket: WebSocket | undefined, context: AudioContext | undefined, playback: VoicePlayback | undefined
let interval: ReturnType<typeof setInterval> | undefined,
  response = '',
  nextCaptionId = 0,
  interrupted = false
let assistantCaption: Caption | undefined
const cutItems = new Set<string>()
let activeTool: { call_id: string; request_id: string } | undefined
const microphone = useVoiceInput({
  frame(pcm, confirmedMode) {
    if (!ready.value || configuring.value) return false
    if (caps?.value?.realtime_voice.mode === 'mock' && confirmedMode !== 'manual' && quietFrame(pcm)) return false
    if (!send({ type: 'audio.append', audio: pcmBase64(pcm) })) return false
    audioStarted.value = true
    return true
  },
  commit: hasAudio => { if (hasAudio) send({ type: 'audio.commit' }) },
  unavailable: () => { micHint.value = fallback }
})
const { micReady, acquiring, recording, committing } = microphone
const settingsLocked = computed(() => configuring.value || audioStarted.value || recording.value || committing.value)
const canConnect = computed(() => canAnalyze(props.count) && !!caps?.value?.realtime_voice.available)
function log(text: string) {
  if (events.value.at(-1) !== text) events.value = [...events.value.slice(-7), text]
}
function caption(role: string, text: string) {
  captions.value = [...captions.value.slice(-15), { id: ++nextCaptionId, role, text }]
  return captions.value[captions.value.length - 1]
}
function send(event: ClientVoiceEvent) {
  if (!socket || socket.readyState !== WebSocket.OPEN) return false
  try { socket.send(JSON.stringify(event)); return true } catch { return false }
}
function configure() {
  if (!ready.value || settingsLocked.value) return
  // 确认前暂停旧采集，避免尚在途中的旧帧抢先锁定云端设置。
  microphone.close()
  configuring.value = send({ type: 'session.configure', mode: mode.value, threshold: 0.5, silence_duration_ms: silence.value })
}
function interrupt(notify = true) {
  // 下一轮可能恰好早于定时回执。先按设备时钟结算已播完的回答。
  if (notify && playback?.item && playback.complete && playback.drained) {
    tick()
    return
  }
  if (interrupted || (!response && !playback?.item && !activeTool)) return
  const pos = playback?.position() ?? { played_ms: 0, played_text: '' }
  if (playback?.item) cutItems.add(playback.item)
  playback?.clear()
  speaking.value = false
  interrupted = true
  activeTool = undefined
  response = ''
  if (assistantCaption)
    assistantCaption.text =
      pos.played_text ||
      (pos.played_ms ? '已播放约 ' + (pos.played_ms / 1000).toFixed(1) + ' 秒，随后被打断。' : '已打断')
  assistantCaption = undefined
  if (notify) send({ type: 'interrupt', ...pos })
  status.value = '已打断'
  log('插话打断')
}
function tick() {
  if (!playback?.item || interrupted) return
  const finished = playback.complete && playback.drained
  send({ type: 'playback', ...playback.position() })
  if (finished) {
    playback.clear()
    response = ''
    assistantCaption = undefined
    speaking.value = false
    if (status.value === '语音播报中') status.value = '正在倾听'
  }
}
function receive(e: ServerVoiceEvent) {
  switch (e.type) {
    case 'session.ready':
      ready.value = true
      configure()
      break
    case 'session.updated':
      if (!configuring.value) break
      configuring.value = false
      mode.value = e.mode
      silence.value = e.silence_duration_ms
      if (status.value === '连接中') {
        status.value = '正在倾听'
        log('开始倾听')
      }
      enableMic()
      break
    case 'input_audio_buffer.speech_started':
      if (response || playback?.item || activeTool) interrupt()
      else {
        status.value = '正在倾听'
        log('听到说话声')
      }
      break
    case 'interrupted':
      // 服务端已完成打断，这里只停本地播放，不重复取消上游回答。
      interrupt(false)
      break
    case 'conversation.item.input_audio_transcription.completed':
      if (e.transcript) caption('我', e.transcript)
      break
    case 'response.created':
      error.value = ''
      playback?.clear()
      response = e.response_id
      interrupted = false
      assistantCaption = undefined
      speaking.value = false
      break
    case 'response.audio.delta':
    case 'response.audio_transcript.delta':
      if (!response || interrupted || (e.response_id && e.response_id !== response) || cutItems.has(e.item_id))
        break
      if (playback) playback.item = e.item_id
      if (e.type === 'response.audio.delta') {
        playback?.append(e.delta)
        speaking.value = !!playback
        status.value = '语音播报中'
        log('播报回答')
      } else {
        assistantCaption ??= caption('语音助手', '')
        assistantCaption.text += e.delta
        if (playback) playback.text += e.delta
      }
      break
    case 'response.done':
      if (e.response_id === response && !interrupted) {
        if (playback) playback.complete = true
        if (!playback?.item) response = ''
        if (!speaking.value && status.value !== '正在分析材料') status.value = '正在倾听'
        tick()
      }
      break
    case 'tool_call_started':
      error.value = ''
      interrupted = false
      activeTool = e
      status.value = '正在分析材料'
      log('调用多源分析')
      break
    case 'decision_answer_ready':
      if (e.answer.topic_id === props.topicId) {
        emit('answer', e.answer)
        log('分析结果已发布')
        if (activeTool && e.call_id === activeTool.call_id && e.answer.request_id === activeTool.request_id) {
          error.value = ''
          activeTool = undefined
          if (status.value === '正在分析材料') status.value = '正在倾听'
        }
      }
      break
    case 'error':
      if ((e.call_id && e.call_id !== activeTool?.call_id) || (e.request_id && e.request_id !== activeTool?.request_id)) break
      error.value = topicError(new Error(e.message), e.code)
      if (configuring.value && !e.call_id && !e.request_id) disconnect()
      else {
        activeTool = undefined
        if (!speaking.value) status.value = '正在倾听'
      }
      break
  }
}
function enableMic() {
  if (!ready.value || configuring.value) return
  if (!micAvailable.value || !context) {
    micHint.value = fallback
    return
  }
  micHint.value = ''
  void microphone.open(context, mode.value)
}
function toggleMic() {
  if (!ready.value || configuring.value || mode.value !== 'manual' || !micReady.value || committing.value) return
  if (!recording.value && (speaking.value || activeTool)) interrupt()
  microphone.toggle()
}
function disconnect() {
  ready.value = connected.value = false
  const ws = socket
  if (ws) {
    send({ type: 'close' })
    ws.onmessage = ws.onclose = ws.onerror = null
    socket = undefined
    ws.close()
  }
  microphone.close()
  configuring.value = audioStarted.value = false
  activeTool = undefined
  clearInterval(interval)
  playback?.clear()
  playback = undefined
  if (context) void context.close().catch(() => {})
  context = undefined
  interrupted = false
  response = ''
  assistantCaption = undefined
  cutItems.clear()
  speaking.value = false
  status.value = '未连接'
}
function connect() {
  if (connected.value || !canConnect.value) return
  error.value = ''
  micHint.value = ''
  captions.value = []
  events.value = []
  try {
    // 用户点击时唤醒输出设备，即使麦克风权限被拒，文字仍可发起实时对话。
    try {
      context = new AudioContext()
      void context.resume().catch(() => {
        micHint.value = '音频设备暂不可用，可继续查看实时字幕。'
      })
      playback = new VoicePlayback(context)
    } catch {
      micHint.value = fallback
    }
    const ws = (socket = new WebSocket(realtimeUrl(props.topicId)))
    connected.value = true
    status.value = '连接中'
    ws.onmessage = (event) => {
      if (ws === socket)
        try {
          receive(JSON.parse(event.data))
        } catch {
          error.value = '实时消息无法读取，请重新连接。'
          disconnect()
        }
    }
    ws.onerror = () => {
      error.value = '实时语音连接失败，请重新连接。'
    }
    ws.onclose = () => {
      if (ws === socket) {
        disconnect()
        if (typed.value.trim() && !error.value) error.value = disconnectedDraftHint
        log('会话已结束')
      }
    }
    interval = setInterval(tick, 200)
  } catch (e) {
    error.value = topicError(e)
    disconnect()
  }
}
function sendText() {
  const text = typed.value.trim()
  if (!text) return
  if (speaking.value || activeTool) interrupt()
  if (!ready.value || !send({ type: 'text', text })) {
    disconnect()
    error.value = disconnectedDraftHint
    return
  }
  caption('我', text)
  typed.value = savedText.value = ''
  safeSessionRemove(textKey)
}
defineExpose({ connected, status, disconnect })
onBeforeUnmount(disconnect)
</script>
<template>
  <div class="voice-body">
      <ProgressBar v-if="status === '正在分析材料'" :label="status" />
      <p v-else class="meta" role="status">{{ status }}</p>
      <div class="form-grid voice-settings">
        <label
          >轮次判断<AppSelect
            v-model="mode"
            label="轮次判断"
            :disabled="settingsLocked"
            :options="modes"
            @change="configure"
        /></label>
        <label v-if="mode === 'server_vad'"
          >静音时长<AppSelect v-model="silence" label="静音时长" :disabled="settingsLocked" :options="pauses" @change="configure"
        /></label>
      </div>
      <p v-if="audioStarted" class="meta">已开始传送录音。如需更改判停方式或静音时长，请结束会话后重新连接。</p>
      <div class="toolbar-actions voice-actions">
        <button v-if="!connected" class="primary" :disabled="!canConnect" @click="connect">
          连接实时语音
        </button>
        <button v-else @click="disconnect">结束会话</button
        ><button v-if="ready" @click="interrupt()">立即打断</button>
        <button v-if="ready && !micReady && micAvailable" :disabled="acquiring || configuring" @click="enableMic">
          启用麦克风
        </button>
        <button v-if="ready && mode === 'manual'" :disabled="!micReady || committing || configuring" @click="toggleMic">
          {{ recording ? '结束并发送录音' : '开始录音' }}
        </button>
      </div>
      <p v-if="error" class="notice error" role="alert">{{ error }}</p>
      <p v-if="!connected && !canAnalyze(count)" class="meta">添加至少 3 份材料即可开启实时语音分析。</p>
      <p v-else-if="!caps?.realtime_voice.available" class="meta">实时语音服务暂不可用，可使用其他提问方式。</p>
      <p v-if="!error && (micHint || !micAvailable)" class="notice amber">{{ micHint || fallback }}</p>
      <form v-if="ready || typed.trim()" class="voice-message" @submit.prevent="sendText">
        <label for="voice-text">在实时会话中打字</label>
        <input id="voice-text" v-model="typed" />
        <button type="submit" :disabled="!connected || !ready || !typed.trim()">发送文字</button>
      </form>
      <div class="topic-scroll voice-captions" role="log" aria-live="polite" aria-relevant="additions" aria-label="实时字幕">
        <p v-for="c in captions" :key="c.id">
          <strong>{{ c.role }}：</strong>{{ c.text }}
        </p>
      </div>
      <p v-if="events.length" class="meta">{{ events.join(' · ') }}</p>
  </div>
</template>
