const sampleRate = 16000
export const pcmBytesPerSecond = sampleRate * 2

// 采集器已经输出单声道小端 PCM16，WAV 头后可直接拼接各帧（包括不足一帧的尾音）。
export function questionWav(frames: ArrayBuffer[]): File {
  const dataBytes = frames.reduce((total, frame) => total + frame.byteLength, 0)
  const header = new ArrayBuffer(44)
  const view = new DataView(header)
  const tag = (offset: number, text: string) => new Uint8Array(header, offset, 4).set(new TextEncoder().encode(text))
  tag(0, 'RIFF')
  view.setUint32(4, 36 + dataBytes, true)
  tag(8, 'WAVE')
  tag(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, pcmBytesPerSecond, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  tag(36, 'data')
  view.setUint32(40, dataBytes, true)
  return new File([header, ...frames], 'voice-question.wav', { type: 'audio/wav' })
}
