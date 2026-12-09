// 采样时钟由浏览器音频设备提供；网络抵达时间不代表用户已经听到。
export class VoicePlayback {
  private nodes = new Set<AudioBufferSourceNode>()
  private spans: { start: number; duration: number }[] = []
  private end = 0
  text = ''
  item = ''
  complete = false
  constructor(private readonly ctx: AudioContext) {}
  append(base64: string) {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0))
    if (!bytes.length || bytes.length % 2) throw new Error('收到的语音片段无法播放。')
    const view = new DataView(bytes.buffer),
      buffer = this.ctx.createBuffer(1, bytes.length / 2, 24000)
    const samples = buffer.getChannelData(0)
    for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768
    const node = this.ctx.createBufferSource()
    node.buffer = buffer
    node.connect(this.ctx.destination)
    const start = Math.max(this.ctx.currentTime, this.end)
    this.end = start + buffer.duration
    this.spans.push({ start, duration: buffer.duration })
    this.nodes.add(node)
    node.onended = () => {
      this.nodes.delete(node)
      node.disconnect()
    }
    node.start(start)
  }
  get drained() {
    return this.now() >= this.end
  }
  private now() {
    return this.ctx.getOutputTimestamp?.().contextTime ?? this.ctx.currentTime
  }
  position() {
    const now = this.now()
    const seconds = this.spans.reduce((sum, s) => sum + Math.min(s.duration, Math.max(0, now - s.start)), 0)
    // 下行字幕没有词级时间戳。播完才确认整段字幕，中途用实播毫秒让服务端截取音频。
    return {
      played_ms: Math.floor(seconds * 1000),
      played_text: this.complete && this.spans.length && this.drained ? this.text : '',
      item_id: this.item || undefined
    }
  }
  clear() {
    for (const node of this.nodes) {
      node.onended = null
      node.stop()
      node.disconnect()
    }
    this.nodes.clear()
    this.spans = []
    this.end = 0
    this.text = ''
    this.item = ''
    this.complete = false
  }
}
export function pcmBase64(buffer: ArrayBuffer) {
  return btoa(String.fromCharCode(...new Uint8Array(buffer)))
}

// 离线语音用相邻语音帧之间的停顿模拟轮次。云端判停始终接收完整的原始音频。
export function quietFrame(buffer: ArrayBuffer) {
  const samples = new DataView(buffer)
  let energy = 0
  for (let i = 0; i < samples.byteLength; i += 2) {
    const amplitude = samples.getInt16(i, true) / 32768
    energy += amplitude * amplitude
  }
  return energy <= (samples.byteLength / 2) * 0.005 ** 2
}
