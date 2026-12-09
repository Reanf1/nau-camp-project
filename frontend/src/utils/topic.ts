import type { InjectionKey, Ref } from 'vue'
import type { Capabilities, DecisionProgress, DecisionRef, MaterialOut, Snapshot } from '../types/stage3'
import { userErrorText } from './errorText.ts'

export const capabilitiesKey: InjectionKey<Readonly<Ref<Capabilities | undefined>>> = Symbol('服务能力')
export const kindLabels = {
  requirement: '需求说明',
  schedule: '排期计划',
  minutes_snapshot: '会议纪要',
  document: '通用文档',
  other: '其他'
} as const
export const formatLabels: Record<MaterialOut['source_format'], string> = {
  paste: '在线文本',
  minutes: '导入纪要',
  txt: '文本文档',
  md: 'Markdown 文档',
  docx: 'Word 文档',
  xlsx: 'Excel 表格',
  pdf: 'PDF 文档'
}
export const analysisStages: Record<DecisionProgress['stage'], string> = {
  preparing: '正在整理材料',
  calling_llm: '模型分析中',
  verifying: '核对原文出处',
  succeeded: '分析已完成',
  failed: '分析未完成'
}
export const canAddMaterial = (count: number) => count < 5
export const canAnalyze = (count: number) => count >= 3 && count <= 5
export function validateDocument(file: File, limit: number) {
  if (!/\.(txt|md|docx|xlsx|pdf)$/i.test(file.name))
    throw new Error('请选择 TXT、Markdown、Word、Excel 或 PDF 文件。')
  if (!file.size) throw new Error('文件为空，请重新选择。')
  if (file.size > limit * 1024 * 1024) throw new Error('单份文件不能超过 ' + limit + ' MiB。')
}
export function lockedSource(snapshot: Snapshot[], ref: DecisionRef) {
  return snapshot.find(
    (s) => s.material_id === ref.material_id && s.material_revision_id === ref.material_revision_id
  )
}
export function evidenceSlice(text: string, ref?: DecisionRef) {
  if (!ref) return { before: text, mark: '', after: '' }
  const chars = Array.from(text)
  if (ref.char_start < 0 || ref.char_end > chars.length || ref.char_end <= ref.char_start)
    throw new Error('这处引文的位置无效。')
  const mark = chars.slice(ref.char_start, ref.char_end).join('')
  if (mark !== ref.quote) throw new Error('这处引文与锁定版本的原文不符。')
  return { before: chars.slice(0, ref.char_start).join(''), mark, after: chars.slice(ref.char_end).join('') }
}
export function topicError(cause: unknown, code?: number) {
  const message = cause instanceof Error ? cause.message : ''
  const businessCode = code ?? (cause instanceof Error && 'code' in cause ? cause.code : undefined)
  if (businessCode === 40901) return '这份材料刚被其他人更新，请读取最新版本核对后再保存。'
  if (businessCode === 40904) return '分析期间材料已更新，请读取新版本后重新分析。'
  if (businessCode === 40906) return '提问内容已改变，请核对后重新分析。'
  if (businessCode === 50201) return '暂时无法得到可核对的分析结果，请重试。'
  if (businessCode === 50401 && message.includes('请求编号')) return '本次分析超时，请重新开始分析。'
  return userErrorText(message, typeof businessCode === 'number' ? businessCode : 0, '操作未完成，请重试。')
}
