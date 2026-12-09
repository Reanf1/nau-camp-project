<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { realtimeUrl } from '../api/stage3'
import type { ClientVoiceEvent, DecisionAnswerOut, ServerVoiceEvent, TurnMode } from '../types/stage3'
import { capabilitiesKey, topicError } from '../utils/topic'
import { useDraftGuard } from '../utils/draftGuard'
import { pcmBase64, quietFrame, VoicePlayback } from '../utils/voiceAudio'
import inputModule from '../audio/pcm-input.worklet.js?url&no-inline'
import AppSelect from './AppSelect.vue'

const props = defineProps<{ topicId: number }>()
const emit = defineEmits<{ answer: [value: DecisionAnswerOut] }>()
const caps = inject(capabilitiesKey),
  expanded = ref(false),
  ready = ref(false),
  connected = ref(false),
  status = ref('未连接')
const mode = ref<TurnMode>('server_vad'),
  silence = ref(800),
  typed = ref(''),
  error = ref(''),
  micHint = ref('')
const captions = ref<{ role: string; text: string }[]>([]),
  events = ref<string[]>([]),
  speaking = ref(false),
  recording = ref(false)
const micReady = ref(false),
  acquiring = ref(false),
  committing = ref(false)
const textKey = 'realtime-draft:' + props.topicId,
  savedText = ref('')
onMounted(() => {
  savedText.value = typed.value = sessionStorage.getItem(textKey) ?? ''
})
useDraftGuard(
  computed(() => typed.value !== savedText.value),
  computed(() => false),
  async () => {
    sessionStorage.setItem(textKey, typed.value)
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
const micAvailable = computed(() => typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getUserMedia)
let socket: WebSocket | undefined, context: AudioContext | undefined, playback: VoicePlayback | undefined
let stream: MediaStream | undefined,
  mic: AudioWorkletNode | undefined,
  source: MediaStreamAudioSourceNode | undefined
let interval: ReturnType<typeof setInterval> | undefined,
  response = '',
  captionIndex = -1,
  interrupted = false
const cutItems = new Set<string>()
let manualAudioSent = false
function log(text: string) {
  if (events.value.at(-1) !== text) events.value = [...events.value.slice(-7), text]
}
function caption(role: string, text: string) {
  captions.value = [...captions.value.slice(-15), { role, text }]
  return captions.value.length - 1
}
function send(event: ClientVoiceEvent) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(event))
}
function configure() {
  if (!ready.value) return
  mic?.port.postMessage(mode.value === 'manual' ? 'stop' : 'start')
  recording.value = false
  committing.value = false
  send({ type: 'session.configure', mode: mode.value, threshold: 0.5, silence_duration_ms: silence.value })
}
function interrupt(notify = true) {
  // 下一轮可能恰好早于定时回执。先按设备时钟结算已播完的回答。
  if (notify && playback?.complete && playback.drained) {
    tick()
    return
  }
  if (interrupted || (!response && !playback?.item && status.value !== '正在分析材料')) return
  const pos = playback?.position() ?? { played_ms: 0, played_text: '' }
  if (playback?.item) cutItems.add(playback.item)
  playback?.clear()
  speaking.value = false
  interrupted = true
  response = ''
  if (captionIndex >= 0)
    captions.value[captionIndex].text =
      pos.played_text ||
      (pos.played_ms ? '已播放约 ' + (pos.played_ms / 1000).toFixed(1) + ' 秒，随后被打断。' : '已打断')
  captionIndex = -1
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
    captionIndex = -1
    speaking.value = false
    if (status.value === '语音播报中') status.value = '正在倾听'
  }
}
function receive(e: ServerVoiceEvent) {
  switch (e.type) {
    case 'session.ready':
      ready.value = true
      status.value = '正在倾听'
      log('开始倾听')
      configure()
      void enableMic()
      break
    case 'session.updated':
      break
    case 'input_audio_buffer.speech_started':
      if (response || playback?.item) interrupt()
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
      playback?.clear()
      response = e.response_id
      interrupted = false
      captionIndex = -1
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
        if (captionIndex < 0) captionIndex = caption('语音助手', '')
        captions.value[captionIndex].text += e.delta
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
      status.value = '正在分析材料'
      log('调用多源分析')
      break
    case 'decision_answer_ready':
      if (e.answer.topic_id === props.topicId) {
        emit('answer', e.answer)
        log('分析结果已发布')
        status.value = '正在倾听'
      }
      break
    case 'error':
      error.value = topicError(new Error(e.message), e.code)
      status.value = '正在倾听'
      break
  }
}
async function enableMic() {
  if (!ready.value || acquiring.value || micReady.value) return
  if (!micAvailable.value || !context?.audioWorklet) {
    micHint.value = fallback
    return
  }
  const session = socket,
    ctx = context
  acquiring.value = true
  micHint.value = ''
  try {
    const media = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true }
    })
    if (session !== socket) {
      media.getTracks().forEach((t) => t.stop())
      return
    }
    stream = media
    await ctx.audioWorklet.addModule(inputModule)
    if (session !== socket) return
    const node = (mic = new AudioWorkletNode(ctx, 'pcm-input', {
      numberOfInputs: 1,
      numberOfOutputs: 1,
      outputChannelCount: [1]
    }))
    source = ctx.createMediaStreamSource(media)
    source.connect(node)
    node.connect(ctx.destination)
    node.port.onmessage = ({ data }) => {
      if (socket !== session || !ready.value) return
      if (data === 'commit') {
        if (committing.value && manualAudioSent) send({ type: 'audio.commit' })
        committing.value = false
      } else if (data instanceof ArrayBuffer && (mode.value !== 'manual' || recording.value || committing.value)) {
        if (caps?.value?.realtime_voice.mode === 'mock' && mode.value !== 'manual' && quietFrame(data)) return
        send({ type: 'audio.append', audio: pcmBase64(data) })
        manualAudioSent = true
      }
    }
    micReady.value = true
    for (const track of media.getAudioTracks())
      track.onended = () => {
        if (stream === media) {
          stopMic()
          micHint.value = fallback
        }
      }
    if (mode.value !== 'manual') node.port.postMessage('start')
  } catch {
    if (session === socket) {
      stopMic()
      micHint.value = fallback
    }
  } finally {
    if (session === socket) acquiring.value = false
  }
}
function stopMic() {
  if (mic) {
    mic.port.onmessage = null
    mic.port.close()
    mic.disconnect()
    mic = undefined
  }
  source?.disconnect()
  source = undefined
  stream?.getTracks().forEach((t) => t.stop())
  stream = undefined
  micReady.value = false
  recording.value = false
  acquiring.value = false
  committing.value = false
}
function toggleMic() {
  if (!mic || committing.value) return
  if (recording.value) {
    committing.value = true
    recording.value = false
    mic.port.postMessage('commit')
  } else {
    if (speaking.value) interrupt()
    manualAudioSent = false
    recording.value = true
    mic.port.postMessage('start')
  }
}
function disconnect() {
  const ws = socket
  if (ws) {
    send({ type: 'close' })
    ws.onmessage = ws.onclose = ws.onerror = null
    socket = undefined
    ws.close()
  }
  ready.value = connected.value = false
  stopMic()
  clearInterval(interval)
  playback?.clear()
  playback = undefined
  if (context) void context.close().catch(() => {})
  context = undefined
  interrupted = false
  response = ''
  captionIndex = -1
  cutItems.clear()
  speaking.value = false
  status.value = '未连接'
}
function connect() {
  if (connected.value) return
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
  if (!ready.value || !text) return
  if (speaking.value) interrupt()
  caption('我', text)
  send({ type: 'text', text })
  typed.value = savedText.value = ''
  sessionStorage.removeItem(textKey)
}
function toggle() {
  expanded.value = !expanded.value
  if (!expanded.value) disconnect()
}
onBeforeUnmount(disconnect)
</script>
<template>
  <section class="paper editor-section">
    <div class="section-head">
      <h2>实时语音对话</h2>
      <button :aria-expanded="expanded" @click="toggle">{{ expanded ? '收起对话' : '展开对话' }}</button>
    </div>
    <div v-if="expanded">
      <p class="meta" role="status">{{ status }}</p>
      <div class="form-grid">
        <label
          >轮次判断<AppSelect
            v-model="mode"
            label="轮次判断"
            :disabled="recording || committing"
            :options="modes"
            @change="configure"
        /></label>
        <label v-if="mode === 'server_vad'"
          >静音时长<AppSelect v-model="silence" label="静音时长" :options="pauses" @change="configure"
        /></label>
      </div>
      <div class="toolbar-actions">
        <button v-if="!connected" class="primary" :disabled="!caps?.realtime_voice.available" @click="connect">
          连接实时语音
        </button>
        <button v-else @click="disconnect">结束会话</button
        ><button v-if="ready" @click="interrupt()">立即打断</button>
        <button v-if="ready && !micReady && micAvailable" :disabled="acquiring" @click="enableMic">
          启用麦克风
        </button>
        <button v-if="ready && mode === 'manual'" :disabled="!micReady || committing" @click="toggleMic">
          {{ recording ? '结束并发送录音' : '开始录音' }}
        </button>
      </div>
      <p v-if="error" class="notice error" role="alert">{{ error }}</p>
      <p v-if="!caps?.realtime_voice.available" class="meta">实时语音服务暂不可用，可使用其他提问方式。</p>
      <p v-if="!error && (micHint || !micAvailable)" class="notice amber">{{ micHint || fallback }}</p>
      <template v-if="ready"
        ><label>在实时会话中打字<input v-model="typed" @keydown.enter.prevent="sendText" /></label
        ><button :disabled="!typed.trim()" @click="sendText">发送文字</button></template
      >
      <div v-if="captions.length" class="topic-scroll voice-captions" aria-label="实时字幕">
        <p v-for="(c, i) in captions" :key="i">
          <strong>{{ c.role }}：</strong>{{ c.text }}
        </p>
      </div>
      <p v-if="events.length" class="meta">{{ events.join(' · ') }}</p>
    </div>
  </section>
</template>
