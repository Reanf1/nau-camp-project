// 两种浏览器采集方式共用同一分帧器，跨回调保留采样位置，每 40 毫秒输出一帧。
export class PcmInputFrames {
  constructor(rate, emit) {
    this.width = rate / 16000
    this.emit = emit
    this.active = false
    this.reset()
  }
  command(action) {
    this.active = action === 'start'
    if (action === 'commit') {
      if (this.count) this.emit(this.frame.slice(0, this.count * 2))
      this.emit('commit')
    }
    this.reset()
  }
  reset() {
    this.frame = new ArrayBuffer(1280)
    this.view = new DataView(this.frame)
    this.count = 0
    this.weight = 0
    this.sum = 0
  }
  process(channels) {
    if (!this.active || !channels?.length) return
    for (let i = 0; i < channels[0].length; i++) {
      let mono = 0
      for (const channel of channels) mono += channel[i] / channels.length
      let left = 1
      while (left > 1e-8) {
        const take = Math.min(left, this.width - this.weight)
        this.sum += mono * take
        this.weight += take
        left -= take
        if (this.weight >= this.width - 1e-8) {
          const value = Math.max(-1, Math.min(1, this.sum / this.width))
          this.view.setInt16(this.count++ * 2, Math.round(value * (value < 0 ? 32768 : 32767)), true)
          this.sum = this.weight = 0
          if (this.count === 640) {
            this.emit(this.frame)
            this.reset()
          }
        }
      }
    }
  }
}

// 由音频线程加载时注册处理器；兼容采集路径只使用上面的分帧器。
if (typeof registerProcessor === 'function') {
  class PcmInput extends AudioWorkletProcessor {
    constructor() {
      super()
      this.frames = new PcmInputFrames(sampleRate, data =>
        this.port.postMessage(data, typeof data === 'string' ? [] : [data]))
      this.port.onmessage = ({ data }) => this.frames.command(data)
    }
    process(inputs) {
      this.frames.process(inputs[0])
      return true
    }
  }
  registerProcessor('pcm-input', PcmInput)
}
