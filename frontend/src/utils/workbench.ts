import type { Document, DocumentVersions, Minutes, RegenerateScope } from '../types/stage1'
import { draftFrom, type MinutesDraft } from './minutesDraft.ts'

// 替换原文和确认录音只核对已保存的纪要，重新生成还要核对页面上保留的旧稿。
export function documentVersions(doc: Document | undefined, minutes?: Minutes | null, mode: 'replace' | 'regenerate' = 'replace'): DocumentVersions {
  const copy = mode === 'regenerate' || minutes?.status === 'saved' ? minutes : null
  return { expected_document_id: doc?.id ?? null, expected_revision_no: copy?.revision_no ?? 0 }
}

export const regenerateOptions = {
  summary: { label: '重新生成摘要', title: '重新生成会议摘要？', success: '已重新生成会议摘要',
    description: '将结合原文与当前已保存的结论、行动项和待确认事项重写会议摘要，下方所有事项卡片会完整保留。' },
  items: { label: '重新生成事项', title: '重新生成全部事项？', success: '已重新生成全部事项',
    description: '将基于最新原文重新生成已确定结论、行动项清单和待确认事项，并覆盖当前事项；会议摘要会完整保留。' },
  all: { label: '重新生成全部', title: '重新生成全部纪要？', success: '已重新生成全部纪要',
    description: '将基于最新原文重新生成会议摘要和全部事项（结论、行动项、待确认），并覆盖当前已保存纪要和未保存编辑。' },
}

export function draftStatus(minutes: Minutes | null, dirty: boolean, saved: boolean) {
  if (dirty) return '有未保存修改'
  if (minutes?.needs_regenerate) return '原文已更新，待重新生成'
  if (minutes?.summary_needs_regenerate) return '事项已更新，摘要待同步'
  return saved ? '已保存' : '尚无已保存纪要'
}

// 只替换所选部分，保留另一部分的本地编辑和撤销快照。
export function applyRegeneratedSection(draft: MinutesDraft, result: Minutes, scope: Exclude<RegenerateScope, 'all'>) {
  const next = draftFrom(result)
  if (scope === 'summary') {
    draft.summary = next.summary
    draft.summary_source_refs = next.summary_source_refs
  } else draft.rows = next.rows
}
