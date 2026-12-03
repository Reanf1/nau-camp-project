import type { ComputedRef, InjectionKey } from 'vue'
import type { Capabilities, Transcript } from '../types/stage1'
import { codepoints } from './codepoint.ts'

export const limitsKey: InjectionKey<ComputedRef<Capabilities['limits'] | undefined>> = Symbol('原文上限')

export interface TranscriptForm {
  mode: 'text' | 'file'
  text: string
  file: File | null
  fileText: string
  fileError: string
  reading: boolean
}

export const newTranscript = (text = ''): TranscriptForm => ({
  mode: 'text', text, file: null, fileText: '', fileError: '', reading: false,
})
export const activeText = (form: TranscriptForm) => form.mode === 'text' ? form.text : form.fileText

function validateFile(file: File | null, maxMb?: number): asserts file is File {
  if (!file || !/\.(txt|docx)$/i.test(file.name)) throw new Error('请选择 .txt 或 .docx 文件')
  if (maxMb && file.size > maxMb * 1024 ** 2) throw new Error('文件超过上传上限 ' + maxMb + ' MB')
}

export async function readTranscriptFile(file: File, maxMb?: number) {
  validateFile(file, maxMb)
  // Word 以原文件提交；只有纯文本需要在浏览器解码并预检字数。
  if (/\.docx$/i.test(file.name)) return ''
  const bytes = await file.arrayBuffer()
  try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes) }
  catch { throw new Error('请使用 UTF-8 编码的 .txt 文件') }
}

export function validatedSource(form: TranscriptForm, max?: number, maxMb?: number): Transcript {
  if (form.mode === 'file') {
    if (form.reading) throw new Error('正在读取文件')
    if (form.fileError) throw new Error(form.fileError)
    validateFile(form.file, maxMb)
    if (/\.docx$/i.test(form.file.name)) return { file: form.file }
  }
  const text = activeText(form)
  if (!text.trim()) throw new Error('会议原文不能为空')
  if (max !== undefined && codepoints(text).length > max) throw new Error('原文超过字数上限，请缩短后重试')
  return form.mode === 'file' && form.file ? { file: form.file } : { raw_text: text }
}
