// 在音频线程混为单声道。跨回调保留小数采样位置，每 40 毫秒发送 640 个样本。
class PcmInput extends AudioWorkletProcessor {
  constructor() {
    super()
    this.active = false
    this.reset()
    this.port.onmessage = ({ data }) => {
      if (data === 'start') {
        this.reset()
        this.active = true
      } else {
        this.active = false
        if (data === 'commit') {
          if (this.count) this.port.postMessage(this.frame.slice(0, this.count * 2))
          this.port.postMessage('commit')
        }
        this.reset()
      }
    }
  }
  reset() {
    this.frame = new ArrayBuffer(1280)
    this.view = new DataView(this.frame)
    this.count = 0
    this.weight = 0
    this.sum = 0
  }
  process(inputs) {
    const channels = inputs[0]
    if (!this.active || !channels?.length) return true
    const width = sampleRate / 16000
    for (let i = 0; i < channels[0].length; i++) {
      let mono = 0
      for (const channel of channels) mono += channel[i] / channels.length
      let left = 1
      while (left > 1e-8) {
        const take = Math.min(left, width - this.weight)
        this.sum += mono * take
        this.weight += take
        left -= take
        if (this.weight >= width - 1e-8) {
          const value = Math.max(-1, Math.min(1, this.sum / width))
          this.view.setInt16(this.count++ * 2, Math.round(value * (value < 0 ? 32768 : 32767)), true)
          this.sum = this.weight = 0
          if (this.count === 640) {
            this.port.postMessage(this.frame, [this.frame])
            this.reset()
          }
        }
      }
    }
    return true
  }
}
registerProcessor('pcm-input', PcmInput)
