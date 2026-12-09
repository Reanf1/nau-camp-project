// 声道采样以设备速率输入，输出为 16 kHz 小端 PCM16 或手动轮次结束通知。
export class PcmInputFrames {
  constructor(sampleRate: number, emit: (data: ArrayBuffer | 'commit') => void)
  command(action: 'start' | 'commit'): void
  process(channels: Float32Array[]): void
}
