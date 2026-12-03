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
export function replaceSpeakers(text: string, names: Record<string, string>) {
  return text.split('\n').map(line => line.replace(labelPrefix, (all, space, label, colon) =>
    Object.hasOwn(names, label) && names[label].trim() ? space + names[label].trim() + colon : all)).join('\n')
}
export const timeLabel = (ms: number) => {
  const seconds = Math.floor(ms / 1000)
  return String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0')
}

// 与服务端 prepare 的署名、句界和相邻同人合段规则一致。记录每一段对应的校对行，核听勾选据此折算为最终段号。
const han = '[\\u3400-\\u9fff\\uf900-\\ufaff\\u{20000}-\\u{323af}]'
const lead = '(?:注意|记住|提醒|比如|例如|补充|情况|问题|原因|结论|说明|重点|关键|方案|建议|不过|但是|另外|顺便|其实|首先|其次|最后|总结|举例|意思是|具体来说)'
const excluded = new RegExp('^(?:' + han + '{5,}|' + lead + han + '*|(?:请|再|小|新|一个|有个|一点|几点|我的|这个)' + lead + ')$', 'u')
const header = /^(?:第.+(?:场|次|轮)会议.*|会议.*|(?:活动)?(?:时间|日期|形式|地点|背景|主题|议程|标题|参会人[员]?|记录人|备注|讨论内容|摘要|部门)|主持人名单)$/u
const signature = /^(?!\d+\s*[:：])([\p{L}\p{N}_·-]{1,32}(?: [A-Za-z\d_-]{1,24})?)\s*[:：](?!\/)\s*/u
const sentences = /.+?(?:[。！？!?；;]+[”’」』"]*|(?<!\d)\.(?=\s|$)|\.(?=\s+[A-Z]|$)|$)/gu
function speakerOf(text: string) {
  const name = text.match(signature)?.[1]
  return name && !excluded.test(name) ? name : null
}
export function proofSegments(text: string) {
  const lines = text.split(/\r?\n/u).map(line => line.trim().replace(/\s+/gu, ' ')).filter(Boolean)
  const rows = lines.map(line => ({
    heading: header.test(line.match(signature)?.[1] ?? ''),
    parts: (line.match(sentences) ?? []).map(s => s.trim()).filter(Boolean),
  }))
  const dialogue = rows.some(row => !row.heading && row.parts.some(speakerOf))
  const segments: { speaker: string | null; first: number; last: number; text: string }[] = []
  let speaker: string | null = null
  rows.forEach(({ heading, parts }, i) => {
    if (heading) { speaker = null; segments.push({ speaker, first: i, last: i, text: lines[i] }); return }
    for (const part of parts) {
      speaker = speakerOf(part) ?? speaker
      const prev = segments.at(-1)
      if (prev && speaker === prev.speaker && (speaker || (dialogue && prev.first === i))) {
        prev.text += (prev.last === i ? '' : '\n') + part; prev.last = i
      } else segments.push({ speaker, first: i, last: i, text: part })
    }
  })
  return segments
}

// 已保存稿使用服务端真实分段，字符位置来自全稿 Unicode 码点。
export function savedProofSegments(doc: Document) {
  const points = Array.from(doc.normalized_text)
  let position = 0, line = 0
  const lineAt = (offset: number) => {
    while (position < offset) if (points[position++] === '\n') line++
    return line
  }
  return doc.segments.map(s => ({ speaker: s.speaker, first: lineAt(s.char_start), last: lineAt(s.char_end), text: s.text }))
}

export function proofState(job: SpeechOut, document?: Document) {
  const confirmed = document && job.confirmed_document_id === document.id ? document : undefined
  return { text: job.final_text ?? job.raw_text ?? '', map: { ...job.speaker_map_json },
    uncertain: confirmed?.segments.filter(s => s.uncertain).map(s => s.segment_index) ?? [] }
}
