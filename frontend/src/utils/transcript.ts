import type { ComputedRef, InjectionKey } from 'vue'
import { ApiError } from '../api/client'
import type { Capabilities, Transcript } from '../types/stage1'
import { codepoints } from './codepoint'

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

export function validatedSource(form: TranscriptForm, max?: number): Transcript {
  if (form.mode === 'file') {
    if (form.reading) throw new Error('正在读取文件')
    if (form.fileError) throw new Error(form.fileError)
    if (!form.file) throw new Error('请选择 .txt 文件')
  }
  const text = activeText(form)
  if (!text.trim()) throw new ApiError(422, 42210, '会议原文不能为空')
  if (max !== undefined && codepoints(text).length > max) throw new ApiError(413, 41300, '原文超过字数上限，请缩短后重试')
  return form.mode === 'file' && form.file ? { file: form.file } : { raw_text: text }
}
