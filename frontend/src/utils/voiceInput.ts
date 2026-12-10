import { ref } from 'vue'
import type { TurnMode } from '../types/stage3'
import { PcmInputFrames } from '../audio/pcm-input.worklet.js'
import workletUrl from '../audio/pcm-input.worklet.js?url&no-inline'

type InputCallbacks = {
  frame: (pcm: ArrayBuffer, mode: TurnMode) => boolean
  commit: (hasAudio: boolean) => void
  unavailable: () => void
}

export function useVoiceInput(callbacks: InputCallbacks) {
  const micReady = ref(false), acquiring = ref(false), recording = ref(false), committing = ref(false)
  let stream: MediaStream | undefined, source: MediaStreamAudioSourceNode | undefined
  let worklet: AudioWorkletNode | undefined, processor: ScriptProcessorNode | undefined
  let command: ((action: 'start' | 'commit') => void) | undefined
  let generation = 0, sent = false

  function close() {
    generation++
    command = undefined
    if (worklet) {
      worklet.port.onmessage = null
      worklet.port.close()
      worklet.disconnect()
      worklet = undefined
    }
    if (processor) {
      processor.onaudioprocess = null
      processor.disconnect()
      processor = undefined
    }
    source?.disconnect()
    source = undefined
    for (const track of stream?.getTracks() ?? []) {
      track.onended = null
      track.stop()
    }
    stream = undefined
    micReady.value = acquiring.value = recording.value = committing.value = sent = false
  }

  async function open(ctx: AudioContext, mode: TurnMode) {
    if (acquiring.value || micReady.value) return
    acquiring.value = true
    const current = ++generation
    function deliver(data: ArrayBuffer | 'commit') {
      if (generation !== current) return
      if (data === 'commit') {
        if (committing.value) callbacks.commit(sent)
        committing.value = false
      } else if (mode !== 'manual' || recording.value || committing.value) {
        if (callbacks.frame(data, mode)) sent = true
      }
    }

    try {
      const media = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true }
      })
      // 麦克风授权可能晚于断开或重连。只释放旧请求拿到的设备。
      if (generation !== current) {
        media.getTracks().forEach(track => track.stop())
        return
      }
      stream = media
      for (const track of media.getAudioTracks()) {
        track.onended = () => {
          if (generation === current) {
            close()
            callbacks.unavailable()
          }
        }
      }
      if (ctx.audioWorklet && typeof AudioWorkletNode !== 'undefined') {
        try {
          await ctx.audioWorklet.addModule(workletUrl)
          if (generation !== current) return
          worklet = new AudioWorkletNode(ctx, 'pcm-input', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1] })
        } catch {
          // 有些浏览器支持设备录音，但无法装载音频线程；下方继续使用同一分帧器。
          if (generation !== current) return
        }
      }
      source = ctx.createMediaStreamSource(media)
      if (worklet) {
        const node = worklet
        node.port.onmessage = ({ data }) => deliver(data)
        command = action => node.port.postMessage(action)
        source.connect(node)
        node.connect(ctx.destination)
      } else {
        const frames = new PcmInputFrames(ctx.sampleRate, deliver)
        processor = ctx.createScriptProcessor(2048, 1, 1)
        processor.onaudioprocess = ({ inputBuffer }) => frames.process([inputBuffer.getChannelData(0)])
        command = action => frames.command(action)
        source.connect(processor)
        processor.connect(ctx.destination)
      }
      micReady.value = true
      if (mode !== 'manual') command('start')
    } catch {
      if (generation === current) {
        close()
        callbacks.unavailable()
      }
    } finally {
      if (generation === current) acquiring.value = false
    }
  }

  function toggle() {
    if (!command || committing.value) return
    if (recording.value) {
      committing.value = true
      recording.value = false
      command('commit')
    } else {
      sent = false
      recording.value = true
      command('start')
    }
  }

  return { micReady, acquiring, recording, committing, open, close, toggle }
}
