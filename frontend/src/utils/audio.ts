import type { Capabilities, Document } from '../types/stage1'
import type { SpeechOut } from '../types/stage2'

export const speechLabels: Record<SpeechOut['status'], string> = {
  uploaded: '已上传，等待转写', transcribing: '正在转写', pending_review: '录音待校对', confirmed: '校对已确认', failed: '转写未完成',
}

export function validateAudio(file: Pick<File, 'name' | 'size'>, limits: Capabilities['limits'], duration?: number) {
  const ext = /\.([^.]+)$/u.exec(file.name)?.[1].toLowerCase()
  if (!ext || !limits.audio_formats.includes(ext)) throw new Error('请选择受支持的录音格式：' + limits.audio_formats.join('、'))
  if (!file.size) throw new Error('录音文件为空')
  if (file.size > limits.max_audio_upload_mb * 1024 ** 2) throw new Error('录音大小超过 ' + limits.max_audio_upload_mb + ' MB')
  if (duration !== undefined && duration > limits.max_audio_duration_seconds) throw new Error('录音时长超过 ' + limits.max_audio_duration_seconds + ' 秒')
}

export function audioDuration(file: File): Promise<number | undefined> {
  // 某些容器仅服务端可解析，浏览器读不到时长时省略该字段。
  return new Promise(resolve => {
    const audio = document.createElement('audio'), url = URL.createObjectURL(file)
    const finish = () => {
      clearTimeout(timer)
      const duration = audio.duration
      audio.onloadedmetadata = audio.onerror = null
      audio.removeAttribute('src'); audio.load(); URL.revokeObjectURL(url)
      resolve(Number.isFinite(duration) && duration > 0 ? duration : undefined)
    }
    const timer = window.setTimeout(finish, 4000)
    audio.preload = 'metadata'
    audio.onloadedmetadata = audio.onerror = finish
    audio.src = url
  })
}

const labelPrefix = /^(\s*)([^：:\n]+?)[ \t]*([：:])/u
export function speakerLabels(text: string, jobLabels: (string | null)[] = []) {
  const labels = new Set(jobLabels.filter((s): s is string => !!s))
  for (const line of text.split(/\r?\n/u)) {
    const name = line.match(labelPrefix)?.[2].trim()
    if (name && /^(?:说话人|speaker)\s*\d+$/iu.test(name)) labels.add(name)
  }
  return [...labels]
}
export function nextSpeakerLabel(labels: string[]) {
  const numbers = labels.map(label => Number(/^(?:说话人|speaker)\s*(\d+)$/iu.exec(label)?.[1] ?? 0))
  return '说话人 ' + (Math.max(0, ...numbers) + 1)
}

export function replaceSpeakers(text: string, names: Record<string, string>, applied: Record<string, string> = {}, original = text) {
  const slots = new Map<string, string[]>()
  for (const label of Object.keys(names)) {
    const previous = Object.hasOwn(applied, label) ? applied[label] || label : label
    slots.set(previous, [...(slots.get(previous) ?? []), label])
  }
  const originalLines = original.split('\n')
  return text.split('\n').map((line, i) => line.replace(labelPrefix, (all, space, prefix, colon) => {
    const matches = slots.get(prefix)
    // 多个声学标签曾被改成同一姓名时，以原始轮次的署名区分。
    const sourceLabel = originalLines[i]?.match(labelPrefix)?.[2]
    let label = prefix
    if (matches?.length === 1) label = matches[0]
    else if (sourceLabel && matches?.includes(sourceLabel)) label = sourceLabel
    return Object.hasOwn(names, label) ? space + (names[label].trim() || label) + colon : all
  })).join('\n')
}
export const timeLabel = (ms: number) => {
  const seconds = Math.floor(ms / 1000)
  return String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0')
}

export function proofState(job: SpeechOut, document?: Document) {
  const confirmed = document && job.confirmed_document_id === document.id ? document : undefined
  return { text: job.final_text ?? job.raw_text ?? '', map: { ...job.speaker_map_json },
    uncertain: confirmed?.segments.filter(s => s.uncertain).map(s => s.segment_index) ?? [] }
}
