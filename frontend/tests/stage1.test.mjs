import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { createSSRApp } from 'vue'
import { parse } from 'vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import { codepoints, highlightSegment, segmentRef, summaryFragments } from '../src/utils/codepoint.ts'
import { actionFieldText, beginItemEdit, buildSubmission, confirmDraftEntry, draftFrom, emptyMessage, firstEmpty, groupedRows, meetingSummary, newItem, serverTarget, summarySource, syncSummaryHeaders, toggleSource, uniqueSentenceRefs } from '../src/utils/minutesDraft.ts'

import { isBackdropPointer } from '../src/utils/dialogPointer.ts'
import { exportFilename } from '../src/utils/exportFilename.ts'
import { answer, decision, useSavedMinutes } from '../src/utils/decisions.ts'
import { applyRegeneratedSection, draftStatus, regenerateOptions } from '../src/utils/workbench.ts'
import { auditChanges, draftChanges, historyEntries } from '../src/utils/auditChanges.ts'
import { userErrorText } from '../src/utils/errorText.ts'
import { calendarDate, calendarDays, currentMeetingTime, hours, localMinute, meetingTime, parseMeetingDate, parseMeetingHour, serverFieldErrors, validateMeeting } from '../src/utils/meetingForm.ts'

test('重复句以全文码点定位，emoji 与生僻字均只占一个偏移', () => {
  const doc = { id: 9, normalized_text: '😀𠮷。重复句。重复句。' }
  const points = codepoints(doc.normalized_text)
  const segment = { segment_index: 2, char_start: 7, char_end: 11 }
  const source = segmentRef(doc, segment, points)
  assert.deepEqual(source, {
    document_id: 9, segment_index: 2, char_start: 7, char_end: 11,
    quote: '重复句。', match_level: 'manual',
  })
  assert.deepEqual(highlightSegment(points, segment, { ...source, char_start: 8, char_end: 10 }), {
    speaker: null, before: '重', mark: '复句', after: '。',
  })
  assert.deepEqual(highlightSegment(points, { segment_index: 1, char_start: 3, char_end: 7 }, source), {
    speaker: null, before: '重复句。', mark: '', after: '',
  })
})

test('只隐藏句首与标签完全相同的说话人及冒号，保留正文中的人名', () => {
  for (const prefix of ['陈晨：', '陈晨 \t:  ']) {
    const points = codepoints(prefix + '先记着，陈晨：今天不定抽奖。')
    const segment = { speaker: '陈晨', segment_index: 0, char_start: 0, char_end: points.length }
    assert.deepEqual(highlightSegment(points, segment), {
      speaker: '陈晨', before: '先记着，陈晨：今天不定抽奖。', mark: '', after: '',
    })
  }
  for (const text of ['赵宁：我来确认。', '陈晨今天记录。', '转述陈晨：我来确认。']) {
    const points = codepoints(text)
    const line = highlightSegment(points, { speaker: '陈晨', segment_index: 0, char_start: 0, char_end: points.length })
    assert.equal(line.speaker, '陈晨')
    assert.equal(line.before, text)
  }
})

test('含前缀整句和局部引文按码点裁到正文，绑定仍取完整原句', () => {
  const doc = { id: 3, normalized_text: '😀。\n𠮷宁 \t：  😀先记着。下句。' }
  const points = codepoints(doc.normalized_text)
  const segment = { speaker: '𠮷宁', segment_index: 1, char_start: 3, char_end: 15 }
  const full = segmentRef(doc, segment, points)
  assert.deepEqual(full, { document_id: 3, segment_index: 1, char_start: 3, char_end: 15,
    quote: '𠮷宁 \t：  😀先记着。', match_level: 'manual' })
  const rendered = (start, end) => highlightSegment(points, segment, { ...full, char_start: start, char_end: end })
  assert.deepEqual(rendered(3, 15), { speaker: '𠮷宁', before: '', mark: '😀先记着。', after: '' })
  assert.deepEqual(rendered(5, 12), { speaker: '𠮷宁', before: '', mark: '😀先', after: '记着。' })
  assert.deepEqual(rendered(11, 13), { speaker: '𠮷宁', before: '😀', mark: '先记', after: '着。' })
  assert.deepEqual(rendered(3, 10), { speaker: '𠮷宁', before: '😀先记着。', mark: '', after: '' })
  assert.equal(rendered(11, 18).mark, '先记着。')
})

test('旧文档的标题不显示发言人标签，标题文字仍可整句高亮', () => {
  for (const title of ['第一场会议', '第三轮会议记录', '会议形式', '会议时间', '活动参会人员', '参会人']) {
    const text = title + '：筹备讨论。'
    const points = codepoints(text)
    const segment = { speaker: title, segment_index: 0, char_start: 0, char_end: points.length }
    assert.deepEqual(highlightSegment(points, segment), { speaker: null, before: text, mark: '', after: '' })
    assert.equal(highlightSegment(points, segment, segmentRef({ id: 4 }, segment, points)).mark, text)
  }
})

function fixture() {
  return {
    revision_no: 4, needs_regenerate: false, summary_needs_regenerate: false, summary: '筹备会', summary_source_refs: [],
    conclusions: [{ ...newItem('conclusion', 41), content: '采用草案' }],
    action_items: [{ ...newItem('action_item', 42), content: '发送草案', owner: '王悦', due_time_display: '2026-12-03 20:00' }],
    pending_items: [
      { ...newItem('question', 11), content: '讨论预算', confidence: 71, ordinal: 1 },
      { ...newItem('action_item', 12), content: '复核资金', confirmation_source: 'unconfirmed', confidence: 83, review_hint: '建议优先检查', ordinal: 2 },
      { ...newItem('conclusion', 13), content: '待定结论', confirmation_source: 'unconfirmed', confidence: 72, ordinal: 3 },
    ],
  }
}

// 在 Node 中渲染工作台的实际模板片段，菜单浮层用具名插槽展开。
const workbench = parse(readFileSync(new URL('../src/views/MeetingWorkbenchView.vue', import.meta.url), 'utf8')).descriptor.template.ast
const descendants = node => [node, ...(node.children ?? []).filter(child => child.tag).flatMap(descendants)]
const workbenchNodes = descendants(workbench)
const directive = (node, name, arg) => node.props?.find(p => p.name === name && p.arg?.content === arg)?.exp?.content
function renderWorkbench(nodes, state) {
  return renderToString(createSSRApp({
    template: '<div>' + nodes.map(node => node.loc.source).join('') + '</div>',
    components: {
      ElDropdown: { template: '<div><slot/><slot name="dropdown"/></div>' },
      ElDropdownMenu: { template: '<ul><slot/></ul>' },
      ElDropdownItem: { props: ['command'], template: '<li :data-scope="command"><slot/></li>' },
      AppDialog: { props: ['title'], template: '<section><h2>{{ title }}</h2><slot/><slot name="actions"/></section>' },
    },
    setup: () => state,
  }))
}

test('已保存纪要提供摘要、事项、全部三个命令，生成中禁用菜单', async () => {
  const menu = workbenchNodes.find(node => node.tag === 'el-dropdown' && directive(node, 'on', 'command') === 'openRegenerate')
  const state = { saved: true, busy: false, operation: '', regenerateOptions, openRegenerate() {} }
  const html = (await renderWorkbench([menu], state)).replaceAll('<!--[-->', '').replaceAll('<!--]-->', '')
  assert.ok(html.includes('重新生成 ▾'))
  assert.ok(html.includes('<li data-scope="summary">重新生成摘要</li><li data-scope="items">重新生成事项</li><li data-scope="all">重新生成全部</li>'), html)
  assert.ok((await renderWorkbench([menu], { ...state, busy: true, operation: 'generate' })).includes('<button disabled>重新生成中…</button>'))
  assert.ok(!(await renderWorkbench([menu], { ...state, saved: false })).includes('重新生成'))
})

test('三种确认弹窗写明覆盖范围，并保留可选的补充提示', async () => {
  const dialog = workbenchNodes.find(node => node.tag === 'AppDialog' && directive(node, 'if') === 'regenerateOpen')
  for (const [scope, title, description] of [
    ['summary', '会议摘要', '下方所有事项卡片会完整保留'],
    ['items', '全部事项', '会议摘要会完整保留'],
    ['all', '全部纪要', '覆盖当前已保存纪要和未保存编辑'],
  ]) {
    const html = await renderWorkbench([dialog], { regenerateOpen: true, regenerateScope: scope, regenerateOptions,
      submission: { patch: { summary: '草稿', delete_item_ids: [41] } }, guidance: '', busy: false,
      closeRegenerate() {}, confirmRegenerate() {} })
    assert.ok(html.includes('<h2>重新生成' + title + '？</h2>'))
    assert.ok(html.includes(description))
    assert.ok(html.includes('补充提示（选填）') && html.includes('<textarea'))
    assert.equal(html.includes('当前未保存的摘要编辑也会被覆盖'), scope === 'summary')
    assert.equal(html.includes('当前未保存的事项编辑也会被覆盖'), scope === 'items')
    assert.equal(regenerateOptions[scope].success, '已重新生成' + title)
  }
})

test('原文和摘要的提示条可同时显示，草稿状态优先于两种待更新状态', async () => {
  const status = workbenchNodes.find(node => node.props?.some(p => p.value?.content === 'draft-status'))
  const notices = workbenchNodes.filter(node => node.tag === 'p' && ['minutes?.needs_regenerate', 'minutes?.summary_needs_regenerate'].includes(directive(node, 'if')))
  for (const [dirty, original, summary, label] of [
    [false, false, false, '已保存'], [false, false, true, '事项已更新，摘要待同步'],
    [false, true, true, '原文已更新，待重新生成'], [true, true, true, '有未保存修改'],
  ]) {
    const minutes = { needs_regenerate: original, summary_needs_regenerate: summary }
    const html = await renderWorkbench([status, ...notices], { minutes, dirty, saved: true, draftStatus })
    assert.ok(html.includes(label))
    assert.equal(html.includes('changed'), dirty || original || summary)
    assert.equal(html.includes('原文已改，待重新生成'), original)
    assert.equal(html.includes('事项已更新，会议摘要尚未同步'), summary)
  }
})

test('用已保存事项生成摘要时，先保存成功才可继续，也可保留草稿或返回编辑', async () => {
  for (const [choice, saved, proceed] of [['accept', true, true], ['accept', false, false], ['discard', false, true], ['cancel', false, false]]) {
    let saves = 0
    const pending = useSavedMinutes('summary', true, async () => { saves++; return saved })
    assert.deepEqual([decision.value.accept, decision.value.discard, decision.value.cancel],
      ['先保存再继续', '基于上次已保存内容继续', '继续编辑'])
    answer(choice)
    assert.equal(await pending, proceed)
    assert.equal(saves, choice === 'accept' ? 1 : 0)
  }
  assert.ok(await useSavedMinutes('summary', false, () => assert.fail('干净草稿无需保存')))
  assert.equal(decision.value, null)
})

test('局部生成只替换所选草稿内容，后续保存只提交保留的编辑', () => {
  const base = fixture(), draft = draftFrom(base)
  draft.rows = draft.rows.filter(row => row.id !== 41)
  const summary = { ...base, revision_no: 5, summary: '重写的摘要', summary_source_refs: [source] }
  applyRegeneratedSection(draft, summary, 'summary')
  assert.equal(draft.summary, summary.summary)
  assert.deepEqual(draft.summary_source_refs, [source])
  assert.deepEqual(buildSubmission(summary, draft).patch, { revision_no: 5, delete_item_ids: [41] })

  draft.summary = '未保存的手写摘要'
  draft.summary_source_refs = []
  const items = { ...summary, revision_no: 6, action_items: [], summary_needs_regenerate: true }
  applyRegeneratedSection(draft, items, 'items')
  assert.deepEqual(draft.rows, draftFrom(items).rows)
  assert.deepEqual(buildSubmission(items, draft).patch, { revision_no: 6, summary: '未保存的手写摘要', summary_source_refs: [] })
})

test('AI 确认和三类待确认卡只改草稿，保存时统一提交确认，议题归入正式结论', () => {
  const base = fixture()
  base.conclusions[0].confirmation_source = 'ai_confirmed'
  const draft = draftFrom(base)
  assert.deepEqual(groupedRows(draft)[2].rows.map(row => row.id), [12, 11, 13])
  for (const id of [11, 12, 13, 41]) {
    assert.equal(confirmDraftEntry(draft, id), true)
    const row = draft.rows.find(item => item.id === id)
    assert.deepEqual([row.confirmation_source, row.confidence, row.review_hint], ['manual_confirmed', 100, null])
  }
  assert.deepEqual(groupedRows(draft).map(group => group.rows.map(row => row.id)), [[41, 11, 13], [42, 12], []])
  assert.equal(draft.rows.find(row => row.id === 11).item_type, 'conclusion')
  assert.deepEqual(buildSubmission(base, draft).patch, {
    revision_no: 4, items: [41, 11, 12, 13].map(id => ({ id, confirm: true })),
  })
  assert.equal(base.pending_items[0].item_type, 'question')
  assert.equal(base.conclusions[0].confirmation_source, 'ai_confirmed')
})

test('单栏时间与负责人可分别编辑或显式清空，保留未改字段及快照', () => {
  const base = fixture(), draft = draftFrom(base)
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
  const row = draft.rows.find(row => row.id === 42)
  row.due_time_display = '周五午饭前'
  assert.deepEqual(buildSubmission(base, draft).patch.items, [{ id: 42, due_time_display: '周五午饭前' }])
  Object.assign(row, { owner: null, due_time_display: '   ' })
  draft.rows = draft.rows.filter(row => row.id !== 41)
  const patch = buildSubmission(base, draft).patch
  assert.deepEqual(patch.items, [{ id: 42, owner: null, due_time_display: null }])
  assert.deepEqual(patch.delete_item_ids, [41])
  assert.equal(base.action_items[0].owner, '王悦')
})

test('空项位置与可见栏目顺序一致，后端下标对应本次 PATCH 中的新草稿', () => {
  const base = fixture(), draft = draftFrom(base)
  draft.rows.push(newItem('conclusion', -1), newItem('question', -2))
  draft.rows.find(row => row.id === 11).content += '上限'
  assert.equal(firstEmpty(draft), -1)
  assert.equal(emptyMessage(draft, -1), '已确定结论 · 结论 2 内容不能为空')
  assert.equal(emptyMessage(draft, 12), '待确认事项 · 待确认行动项 1 内容不能为空')
  const { patch, itemKeys } = buildSubmission(base, draft)
  assert.deepEqual(itemKeys, [11, -1, -2])
  assert.equal(Object.hasOwn(patch.items[2], 'id'), false)
  assert.equal(serverTarget({ target: 'item', item_id: null, item_type: 'question', item_index: 2 }, itemKeys), -2)
  assert.equal(serverTarget({ target: 'item', item_id: 11, item_index: 1 }, itemKeys), 11)
  draft.summary = '  '
  assert.equal(firstEmpty(draft), 'summary')
  assert.equal(serverTarget({ target: 'summary', item_id: null }, itemKeys), 'summary')
  assert.equal(emptyMessage(draft, 'summary'), '会议摘要不能为空')
})

test('会议主题日期小时必填，午夜可选，后端嵌套字段错误保留在对应输入旁', () => {
  const fields = { title: '  ', meeting_date: '', meeting_hour: '' }
  assert.deepEqual(Object.keys(validateMeeting(fields)), ['title', 'meeting_date', 'meeting_hour'])
  assert.equal(hours.length, 24)
  assert.equal(hours.at(-1), '23')
  const valid = { title: '筹备会', meeting_date: '2026-12-01', meeting_hour: '00:00' }
  assert.deepEqual(validateMeeting(valid), {})
  assert.equal(meetingTime(valid), '2026-12-01 00:00')
  assert.deepEqual(serverFieldErrors([{ field: 'body.meeting_hour', message: 'Field required' },
    { field: 'body.participants.1', message: '姓名过长' }]), { meeting_hour: '请输入有效的小时和分钟', participants: '姓名过长' })
})

test('可手输小时和分钟，拒绝越界和秒，日期检查闰年和溢出', () => {
  for (const [input, expected] of [['0', '00:00'], ['09', '09:00'], [' 9:00 ', '09:00'], ['23:34', '23:34'], ['0:59', '00:59']]) {
    assert.equal(parseMeetingHour(input), expected)
  }
  for (const input of ['', '24', '-1', '12:60', '23:5', '15:00:00']) assert.equal(parseMeetingHour(input), null)
  assert.equal(calendarDate(parseMeetingDate('2024-02-29')), '2024-02-29')
  for (const input of ['2026-02-29', '2026-00-06', '2026-12-32', '0000-01-01', '2026-2-1']) {
    assert.equal(parseMeetingDate(input), null)
    assert.ok(validateMeeting({ title: '例会', meeting_date: input, meeting_hour: '00:00' }).meeting_date)
  }
})

test('月历从周日起显示六周，跨年格子保留完整日期', () => {
  const days = calendarDays(parseMeetingDate('2026-12-31'))
  assert.equal(days.length, 42)
  assert.deepEqual(days[0], { value: '2026-11-29', day: 29, inMonth: false })
  assert.deepEqual(days[2], { value: '2026-12-01', day: 1, inMonth: true })
  assert.deepEqual(days.at(-1), { value: '2027-01-09', day: 9, inMonth: false })
  assert.equal(new Set(days.map(day => day.value)).size, 42)
})

test('此刻按北京时间取当前分钟，导入时间用查看者时区保留到分钟', () => {
  assert.deepEqual(currentMeetingTime(new Date('2026-11-30T16:59:59Z')), { meeting_date: '2026-12-01', meeting_hour: '00:59' })
  const instant = new Date(2026, 11, 1, 15, 7, 56)
  assert.equal(localMinute(instant.toISOString()), '2026-12-01 15:07')
})

const source = { document_id: 3, segment_index: 0, char_start: 5, char_end: 8, quote: '甲与乙', match_level: 'exact' }

test('保留待确认校验空白，保留编辑字段和出处，保存时不会请求转正', () => {
  const base = fixture(), draft = draftFrom(base), row = draft.rows.find(item => item.id === 12), fresh = new Set()
  row.content = '   '
  assert.equal(confirmDraftEntry(draft, row.id, fresh, true), false)
  Object.assign(row, { content: '核实预算', owner: ' 李航 ', due_time_display: ' 周五 ', status: 'done', source_refs: [source] })
  assert.equal(confirmDraftEntry(draft, row.id, fresh, true), true)
  assert.ok(groupedRows(draft)[2].rows.includes(row))
  assert.deepEqual([row.confirmation_source, row.confidence, row.review_hint], ['unconfirmed', 83, '建议优先检查'])
  assert.deepEqual(buildSubmission(base, draft).patch.items, [
    { id: 12, content: '核实预算', owner: '李航', due_time_display: '周五', status: 'done', source_refs: [source] },
  ])
  assert.equal(confirmDraftEntry(draft, row.id, fresh), true)
  assert.equal(buildSubmission(base, draft).patch.items[0].confirm, true)
  const local = newItem('action_item', -1, true)
  draft.rows.push(local)
  fresh.add(local.id)
  local.content = '本地待确认事项'
  confirmDraftEntry(draft, local.id, fresh)
  local.content = '只改文案'
  confirmDraftEntry(draft, local.id, fresh, true)
  assert.equal(buildSubmission(base, draft).patch.items[1].confirmation_source, 'unconfirmed')
})

test('更新会议主题和整点只替换匹配的头两行，保留草稿、换行符和正文中的旧主题', () => {
  const next = { title: '例会 $&', meeting_date: '2026-12-03', meeting_hour: '00:00' }
  const header = '会议主题：筹备会\r\n会议时间：2026-12-01 08:00'
  const newHeader = '会议主题：例会 $&\r\n会议时间：2026-12-03 00:00'
  const body = '\r\n正文：筹备会\r\n会议主题：筹备会\r\n'
  const base = { ...fixture(), summary: header + body }, draft = draftFrom(base)
  const previous = base.summary
  base.summary = meetingSummary(base.summary, next)
  draft.summary = syncSummaryHeaders(draft.summary, previous, base.summary)
  assert.equal(draft.summary, newHeader + body)
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
  for (const [edited, expected] of [
    ['会议主题：手写主题\r\n会议时间：2026-12-01 08:00', '会议主题：手写主题\r\n会议时间：2026-12-03 00:00'],
    ['会议主题：筹备会\r\n会议时间：另行通知', '会议主题：例会 $&\r\n会议时间：另行通知'],
    ['完全手写的摘要', '完全手写的摘要'],
  ]) {
    draft.summary = syncSummaryHeaders(edited + body, previous, base.summary)
    assert.equal(buildSubmission(base, draft).patch.summary, expected + body)
  }
  assert.equal(meetingSummary('会议主题：独立的手写标题\n预算另议', next), '会议主题：独立的手写标题\n预算另议')
  assert.equal(meetingSummary('会议主题：过期标题\n会议时间：上周\n备注', next), newHeader.replace('\r\n', '\n') + '\n备注')
})

test('弹窗操作区和日期面板的上下栏都在中间滚动区之外', () => {
  // 验证组件结构，实际像素布局在浏览器协同复验时检查。
  const template = name => parse(readFileSync(new URL('../src/components/' + name + '.vue', import.meta.url), 'utf8')).descriptor.template.ast
  const elements = node => (node.children ?? []).filter(child => child.tag)
  const walk = node => [node, ...elements(node).flatMap(walk)]
  const cssClass = node => node.props?.find(prop => prop.name === 'class')?.value?.content
  const nodes = walk(template('AppDialog'))
  const split = nodes.find(node => elements(node).some(child => cssClass(child) === 'dialog-body'))
  assert.deepEqual(elements(split).map(cssClass), ['dialog-body', 'dialog-actions'])
  const footer = walk(template('MeetingDialog')).find(node => node.props?.some(prop => prop.name === 'slot' && prop.arg?.content === 'actions'))
  assert.equal(walk(footer).filter(node => node.tag === 'button').length, 5)
  const panel = walk(template('DateTimeHourPicker')).find(node => cssClass(node) === 'hour-panel')
  assert.deepEqual(elements(panel).map(cssClass), ['picker-inputs', 'picker-body', 'field-error', 'picker-actions'])
})

test('摘要和卡片按原文版本及句号去重，保留精确切片和摘要锚点，旧稿不会误报修改', () => {
  const refs = [
    { ...source, anchor_texts: ['甲', '甲'] }, { ...source, anchor_texts: ['乙', '甲', ' '] },
    { ...source, document_id: 4 }, { ...source, segment_index: 1 }, { ...source, char_start: 4 }, { ...source, char_end: 9 },
  ]
  const base = { ...fixture(), summary_source_refs: refs }
  base.action_items[0].source_refs = refs
  const draft = draftFrom(base)
  assert.equal(draft.summary_source_refs.length, 3)
  assert.deepEqual(draft.rows.find(row => row.id === 42).source_refs, draft.summary_source_refs)
  assert.equal(draft.summary_source_refs[0].char_start, 5)
  assert.deepEqual(draft.summary_source_refs[0].anchor_texts, ['甲', '乙'])
  assert.deepEqual(uniqueSentenceRefs(draft.summary_source_refs), draft.summary_source_refs)
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
  draft.summary_source_refs[0].anchor_texts.pop()
  assert.deepEqual(refs[0].anchor_texts, ['甲', '甲'])
  assert.equal(buildSubmission(base, draft).patch.summary_source_refs.length, 3)
})

test('摘要多个锚点、重复和重叠子句均可高亮，标签字符始终保留为纯文本', () => {
  const summary = '😀甲乙丙、甲乙\n<script>原文</script>'
  const parts = summaryFragments(summary, ['甲乙', '乙丙', '<script>', '甲乙', '', '无匹配'])
  assert.deepEqual(parts.filter(p => p.marked).map(p => p.text), ['甲乙丙', '甲乙', '<script>'])
  assert.equal(parts.map(p => p.text).join(''), summary)
  for (const anchors of [undefined, null, [], ['已删除的锚点']]) {
    assert.deepEqual(summaryFragments(summary, anchors), [{ text: summary, marked: false }])
  }
})

test('本地确认合并正文、负责人、期限及其他草稿；校验失败保留编辑内容和确认状态', () => {
  const base = fixture(), draft = draftFrom(base), row = draft.rows.find(item => item.id === 12)
  Object.assign(row, { content: '  ', owner: ' 李航 ', due_time_display: ' 周五 ' })
  assert.equal(confirmDraftEntry(draft, 12), false)
  assert.equal(row.confirmation_source, 'unconfirmed')
  assert.equal(row.owner, ' 李航 ')
  row.content = '复核本周资金'
  assert.equal(confirmDraftEntry(draft, 12), true)
  assert.equal(row.owner, '李航')
  assert.equal(row.due_time_display, '周五')
  draft.rows = draft.rows.filter(item => item.id !== 41)
  draft.summary = '  '
  assert.equal(confirmDraftEntry(draft, 'summary'), false)
  draft.summary = '手写摘要'
  assert.equal(confirmDraftEntry(draft, 'summary'), true)
  assert.deepEqual(buildSubmission(base, draft).patch, {
    revision_no: 4, summary: '手写摘要', delete_item_ids: [41],
    items: [{ id: 12, content: '复核本周资金', owner: '李航', due_time_display: '周五', confirm: true }],
  })
  assert.equal(base.conclusions.length, 1)
  assert.equal(base.pending_items[1].owner, null)
})

test('初次填写点取消仅丢弃该新卡，再次编辑点取消还原正文、行动字段和出处', () => {
  const base = fixture(), draft = draftFrom(base)
  const row = newItem('action_item', -1, true), other = newItem('question', -2), fresh = new Set([-1, -2])
  draft.rows.push(row, other)
  const cancelFirst = beginItemEdit(draft, other, fresh)
  assert.equal(confirmDraftEntry(draft, other.id, fresh), false)
  cancelFirst()
  assert.equal(draft.rows.includes(other), false)
  assert.deepEqual([...fresh], [-1])
  Object.assign(row, { content: '核对预算', owner: '李航', due_time_display: '周五', source_refs: [source] })
  assert.equal(confirmDraftEntry(draft, row.id, fresh), true)
  const cancelAgain = beginItemEdit(draft, row, fresh)
  Object.assign(row, { content: '', owner: '王悦', due_time_display: null, status: 'done' })
  row.source_refs.pop()
  cancelAgain()
  assert.ok(draft.rows.includes(row))
  assert.deepEqual([row.content, row.owner, row.due_time_display, row.status, row.source_refs, row.confirmation_source],
    ['核对预算', '李航', '周五', 'open', [source], 'unconfirmed'])
  const savedRow = draft.rows.find(item => item.id === 42)
  const cancelSaved = beginItemEdit(draft, savedRow, fresh)
  savedRow.content = '已改'
  cancelSaved()
  draft.rows = draft.rows.filter(item => item !== row)
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
})

test('错误提示不带业务码、排查编号或英文异常，保留有意义的长度限制', () => {
  assert.equal(userErrorText('会议原文不能为空 · 42210 · 排查编号 abcd', 42210), '会议原文不能为空')
  assert.equal(userErrorText('会议主题最多 255 个字符'), '会议主题最多 255 个字符')
  assert.equal(userErrorText('Request failed with status code 502'), '操作未成功，请重试')
  assert.doesNotMatch(userErrorText('请求参数错误 · 42200', 42200), /42200|参数/)
  assert.deepEqual(serverFieldErrors([{ field: 'body.title', message: '请填写主题 · 42200' }]), { title: '请填写主题' })
})

const audit = (action, before_json, after_json) => auditChanges({ action, before_json, after_json })

test('增删事项只记录卡片变化，摘要待同步标记和原有出处不产生摘要记录', () => {
  const empty = { ...fixture(), summary: '核心结论（共 0 项）：暂无已确认结论。', conclusions: [], summary_source_refs: [source] }
  const filled = { ...empty, conclusions: [{ ...newItem('conclusion', 40), content: '采用草案', source_refs: [source] }],
    summary_needs_regenerate: true }
  for (const [before, after, change] of [[empty, filled, '新增卡片：采用草案'], [filled, empty, '删除卡片：采用草案']]) {
    const draft = draftFrom(before)
    draft.rows = draftFrom(after).rows
    const expected = [{ title: '已确定结论 1', items: [change] }]
    assert.deepEqual(draftChanges(before, draft), expected)
    assert.deepEqual(audit('edit', before, after), expected)
  }
})

test('主题修改按主题、整点和参会人逐字段对比，忽略未改的字段及保存时间', () => {
  const before = { title: '例会', meeting_date: '2026-11-30', meeting_hour: '15:00', participants: [] }
  const after = { ...before, title: '筹备例会', meeting_hour: '14:00', participants: ['李航'] }
  assert.deepEqual(audit('update_meeting', before, after), [{ title: '会议信息', items: [
    '会议主题：例会 → 筹备例会', '会议时间：2026-11-30 15:00 → 2026-11-30 14:00', '参会人：未提及 → 李航',
  ] }])
  assert.deepEqual(audit('update_meeting', before, { ...before, updated_at: '另一天' }), [])
})

test('同一卡片的确认、字段与出处合在一组，两种人工确认都省略自动满分及清空提醒', () => {
  const before = fixture()
  Object.assign(before.conclusions[0], { confirmation_source: 'ai_confirmed', confidence: 95, review_hint: '建议优先检查' })
  const after = structuredClone(before)
  Object.assign(after.conclusions[0], { confirmation_source: 'manual_confirmed', confidence: 100, review_hint: null })
  after.summary = '新摘要'
  after.summary_source_refs = [source]
  const moved = after.pending_items.splice(1, 1)[0]
  Object.assign(moved, { owner: '李航', due_time_display: '2026-12-04 12:00', confirmation_source: 'manual_confirmed',
    confidence: 100, review_hint: null, source_refs: [source] })
  after.action_items.push(moved)
  after.conclusions.push({ ...newItem('conclusion', 90), content: '定在周一' })
  after.pending_items.shift()
  assert.deepEqual(audit('edit', before, after), [
    { title: '会议摘要', items: ['正文：筹备会 → 新摘要', '新增出处：第 1 段'] },
    { title: '已确定结论 1', items: ['转为人工确认'] },
    { title: '已确定结论 2', items: ['新增卡片：定在周一'] },
    { title: '行动项 2', items: ['从待确认行动项移入行动项清单，并转为人工确认', '负责人：未提及 → 李航',
      '截止时间：未提及 → 2026-12-04 12:00', '新增出处：第 1 段'] },
    { title: '待确认议题 1', items: ['删除卡片：讨论预算'] },
  ])
})

test('没有发生人工确认时，单独变更的置信度及核对提醒继续展示', () => {
  const before = fixture(), after = structuredClone(before)
  Object.assign(after.pending_items[1], { confidence: 91, review_hint: null })
  assert.deepEqual(audit('edit', before, after), [
    { title: '待确认行动项 2', items: ['置信度：83% → 91%', '核对提醒：建议优先检查 → 无'] },
  ])
})

test('出处按文档和段号增量对比，新增、移除、换句和调整定位只列相关段号', () => {
  const ref = n => ({ ...source, segment_index: n - 1, quote: '这段完整引文不应出现在修改记录里。'.repeat(30) })
  const refs = (before, after) => audit('edit', { summary_source_refs: before }, { summary_source_refs: after })
  const summary = (...items) => [{ title: '会议摘要', items }]
  const [a, b, c, d] = [5, 6, 8, 10].map(ref)
  assert.deepEqual(refs([d], [c, d, a, c]), summary('新增出处：第 5、8 段'))
  assert.deepEqual(refs([d, b], [d]), summary('移除出处：第 6 段'))
  assert.deepEqual(refs([d, b], [d, a]), summary('出处变更：新增第 5 段，移除第 6 段'))
  assert.deepEqual(refs([b, d], [d, { ...b, char_end: 12 }]), summary('调整出处定位：第 6 段'))
  assert.deepEqual(refs([b], [{ ...b, document_id: 9 }]), summary('出处变更：新增第 6 段，移除第 6 段（来自不同原文）'))
  assert.deepEqual(refs([a, b], [b, b, a]), [])
  assert.deepEqual(refs([a], [{ ...a, anchor_texts: ['新子句'] }]), summary('调整对应的摘要子句：第 5 段'))
  assert.deepEqual(refs([{ ...a, anchor_texts: ['甲', '乙'] }], [{ ...a, anchor_texts: ['乙', '甲'] }]), [])
})

test('替换原文、重新生成和删除记录直接说明发生的操作', () => {
  assert.deepEqual(audit('replace_document', { version: 1 }, { version: 2 }), [{ title: '会议原文', items: ['已替换会议原文，之前导入的原文已保留'] }])
  assert.deepEqual(audit('regenerate_summary', null, fixture()), [{ title: '会议摘要', items: ['结合当前事项重新生成了会议摘要'] }])
  assert.deepEqual(audit('regenerate_items', fixture(), null), [{ title: '会议事项', items: ['基于最新原文重新生成了结论、行动项和待确认事项'] }])
  assert.deepEqual(audit('regenerate_overwrite', null, fixture()), [{ title: '会议纪要', items: ['已根据最新原文重新生成并保存纪要', '已确定结论 1 项，行动项 1 项，待确认事项 3 项'] }])
  assert.deepEqual(audit('delete', { deleted: false }, { deleted: true }), [{ title: '会议信息', items: ['会议已从会议列表中移除'] }])
})

test('新卡确认留在草稿，新议题继续待确认，最终提交省略临时 ID', () => {
  for (const [kind, group] of [['conclusion', 'conclusions'], ['action_item', 'action_items'], ['question', 'pending_items']]) {
    const base = fixture(), draft = draftFrom(base), row = newItem(kind, -1), fresh = new Set([row.id])
    draft.rows.push(row)
    assert.equal(confirmDraftEntry(draft, -1, fresh), false)
    assert.ok(fresh.has(row.id))
    row.content = '发出会议通知'
    assert.equal(confirmDraftEntry(draft, -1, fresh), true)
    assert.equal(fresh.has(row.id), false)
    assert.equal(groupedRows(draft).find(g => g.key === group).rows.includes(row), true)
    const { items } = buildSubmission(base, draft).patch
    assert.deepEqual(items, [{ item_type: kind, content: row.content, owner: null, due_time_display: null, status: 'open', source_refs: [] }])
  }
})

test('新增两类待确认卡先留在待确认区，二次确认转正并按最终类型一次保存', () => {
  for (const [kind, formalGroup] of [['question', 'conclusions'], ['action_item', 'action_items']]) {
    const base = fixture(), draft = draftFrom(base), row = newItem(kind, -1, true), fresh = new Set([row.id])
    draft.rows.push(row)
    assert.deepEqual(groupedRows(draft)[2].add, ['question', 'action_item'])
    row.content = '核对预算'
    if (kind === 'action_item') Object.assign(row, { owner: ' 李航 ', due_time_display: ' 周五 ', status: 'done' })
    assert.equal(confirmDraftEntry(draft, row.id, fresh), true)
    assert.equal(row.confirmation_source, 'unconfirmed')
    assert.ok(groupedRows(draft)[2].rows.includes(row))
    const pendingPatch = buildSubmission(base, draft).patch.items[0]
    if (kind === 'action_item') {
      assert.deepEqual(pendingPatch, { item_type: kind, content: row.content, owner: '李航', due_time_display: '周五',
        status: 'done', source_refs: [], confirmation_source: 'unconfirmed' })
    } else {
      assert.equal(pendingPatch.item_type, 'question')
    }
    assert.equal(confirmDraftEntry(draft, row.id, fresh), true)
    assert.ok(groupedRows(draft).find(group => group.key === formalGroup).rows.includes(row))
    assert.equal(row.confirmation_source, 'manual_confirmed')
    assert.equal(row.confidence, 100)
    const formal = buildSubmission(base, draft).patch.items
    assert.equal(formal.length, 1)
    assert.equal(formal[0].item_type, kind === 'question' ? 'conclusion' : 'action_item')
    assert.equal(Object.hasOwn(formal[0], 'id'), false)
    assert.equal(Object.hasOwn(formal[0], 'confirmation_source'), false)
  }
})

test('本次修改按摘要行和卡片列出草稿中的增删、确认和字段变化，不产生历史记录', () => {
  const base = fixture()
  base.summary = '会议主题：筹备会\n预算：两万元'
  const draft = draftFrom(base)
  assert.deepEqual(draftChanges(base, draft), [])
  draft.summary = '会议主题：动员会\n预算：两万元'
  draft.summary_source_refs.push(source)
  draft.rows.find(row => row.id === 12).owner = '赵宁'
  confirmDraftEntry(draft, 12)
  draft.rows = draft.rows.filter(row => row.id !== 41)
  draft.rows.push({ ...newItem('conclusion', -1), content: '现场报名' })
  assert.deepEqual(draftChanges(base, draft), [
    { title: '会议摘要', items: ['会议主题：筹备会 → 动员会', '新增出处：第 1 段'] },
    { title: '已确定结论 1', items: ['新增卡片：现场报名'] },
    { title: '行动项 2', items: ['从待确认行动项移入行动项清单，并转为人工确认', '负责人：未提及 → 赵宁'] },
    { title: '已确定结论 1', items: ['删除卡片：采用草案'] },
  ])
  assert.equal(base.revision_no, 4)
})

test('负责人和期限各自显示待确认或未提及，确认其他字段不会清空待确认状态', () => {
  const base = fixture()
  Object.assign(base.action_items[0], { owner: null, owner_status: 'tbd', due_time_display: null, due_date_status: 'unmentioned', confirmation_source: 'ai_confirmed' })
  const draft = draftFrom(base), row = draft.rows.find(row => row.id === 42)
  assert.equal(actionFieldText(row.owner, row.owner_status), '待确认')
  assert.equal(actionFieldText(row.due_time_display, row.due_date_status), '未提及')
  assert.equal(actionFieldText(null, 'tbd'), '待确认')
  assert.equal(actionFieldText('周五下班前', 'tbd'), '周五下班前')
  confirmDraftEntry(draft, row.id)
  assert.deepEqual(buildSubmission(base, draft).patch.items, [{ id: 42, confirm: true }])
  const changed = structuredClone(base)
  Object.assign(changed.action_items[0], { owner_status: 'unmentioned', due_date_status: 'tbd' })
  assert.deepEqual(audit('edit', base, changed), [{ title: '行动项 1', items: ['负责人：待确认 → 未提及', '截止时间：未提及 → 待确认'] }])
})

test('六行摘要按实际栏目对比，插入或删除不会带出未变原句', () => {
  const before = ['会议主题：原主题', '会议时间：周三', '本次会议主要讨论：保持原样', '核心结论（共 1 项）：草案', '行动待办：发邮件', '其他重要信息：旧备注']
  const after = ['会议主题：新主题', before[1], '地点：一号厅', before[2], '核心结论（共 1 项）：定稿', before[4]]
  const changes = audit('edit', { summary: before.join('\n') }, { summary: after.join('\n') })
  assert.deepEqual(changes, [{ title: '会议摘要', items: [
    '会议主题：原主题 → 新主题', '新增：地点：一号厅',
    '核心结论（共 1 项）：草案 → 定稿', '删除：其他重要信息：旧备注',
  ] }])
})

test('手改栏目计数和正文数字均显示实际差异，草稿与历史一致', () => {
  const base = { ...fixture(), summary: '核心结论（共 2 项）：相同正文\n行动待办：核实物料（共 4 项）' }
  const draft = draftFrom(base)
  draft.summary = '核心结论（共 3 项）：相同正文\n行动待办：核实物料（共 5 项）'
  const expected = [{ title: '会议摘要', items: ['新增：核心结论（共 3 项）：相同正文',
    '行动待办：核实物料（共 4 项） → 核实物料（共 5 项）', '删除：核心结论（共 2 项）：相同正文'] }]
  assert.deepEqual(draftChanges(base, draft), expected)
  assert.deepEqual(audit('edit', base, { ...base, summary: draft.summary }), expected)
})

test('按每次保存的时间倒序展示并独立计数，同一时刻的记录也不合并', () => {
  const first = { id: 1, action: 'update_meeting', created_at: '2026-12-01T16:00:00+08:00', before_json: { title: '例会' }, after_json: { title: '例会' } }
  const second = { ...first, id: 2, created_at: '2026-12-02T10:00:00+08:00', after_json: { title: '项目例会', participants: ['王悦'] } }
  const third = { ...second, id: 3, action: 'edit', before_json: { summary: '讨论会' }, after_json: { summary: '已决定' } }
  const logs = [second, first, third]
  const entries = historyEntries(logs)
  assert.deepEqual(entries.map(({ log, count }) => [log.id, count]), [[3, 1], [2, 2], [1, 0]])
  assert.deepEqual(entries[0].changes, [{ title: '会议摘要', items: ['正文：讨论会 → 已决定'] }])
  assert.deepEqual(logs.map(log => log.id), [2, 1, 3])
})

test('自定义摘要在相邻未改行间比对，重复行按出现次数处理', () => {
  const changes = (a, b) => audit('edit', { summary: a }, { summary: b })
  const summary = (...items) => [{ title: '会议摘要', items }]
  assert.deepEqual(changes('旧开头\n共同句\n共同句\n旧结尾', '新开头\n共同句\n共同句\n新结尾'), summary(
    '第 1 行：旧开头 → 新开头', '第 4 行：旧结尾 → 新结尾'))
  assert.deepEqual(changes('甲\n甲\n乙', '甲\n乙'), summary('删除：甲'))
  assert.deepEqual(changes('甲\n乙', '新增\n甲\n乙'), summary('新增：新增'))
  assert.deepEqual(changes('甲\n乙', '乙\n甲'), summary('调整了行序或排版'))
})

test('摘要悬停优先预览对应锚点，移开回到锁定项，再次点击解除锁定', () => {
  const a = { ...source, anchor_texts: ['筹备'] }, b = { ...source, segment_index: 1, anchor_texts: ['宣传'] }
  const first = { target: 'summary', index: 0, source: a }, second = { target: 'summary', index: 1, source: b }
  let locked = toggleSource(null, first)
  const marked = preview => summaryFragments('筹备和宣传', summarySource(locked, preview)?.anchor_texts).filter(p => p.marked).map(p => p.text)
  assert.deepEqual(marked(b), ['宣传'])
  assert.equal(locked.source, a)
  assert.deepEqual(marked(null), ['筹备'])
  locked = toggleSource(locked, second)
  assert.deepEqual(marked(null), ['宣传'])
  locked = toggleSource(locked, second)
  assert.equal(locked, null)
  assert.deepEqual(marked(null), [])
  locked = { ...first, target: 42 }
  assert.deepEqual(marked(a), ['筹备'])
  assert.deepEqual(marked(null), [])
  assert.equal(toggleSource(locked, first), first)
})

test('导出名保留会议日期、中文主题和正确扩展名，清理 Windows 非法字符', () => {
  const meeting = { meeting_date: '2026-12-01', title: 'AI 应用实践分享会筹备讨论' }
  for (const format of ['docx', 'xlsx', 'md']) {
    assert.equal(exportFilename(meeting, format), '2026-12-01_AI 应用实践分享会筹备讨论.' + format)
  }
  assert.equal(exportFilename({ ...meeting, title: '  筹备/宣\\传:排*期?"<>|方案. ' }, 'md'), '2026-12-01_筹备 宣 传 排 期 方案.md')
  assert.equal(exportFilename({ ...meeting, title: '  ' }, 'xlsx'), '2026-12-01_会议纪要.xlsx')
  assert.equal(exportFilename({ ...meeting, title: '会'.repeat(100) }, 'md'), '2026-12-01_' + '会'.repeat(73) + '.md')
  const serverName = '2026-12-02_新会议主题.docx'
  assert.equal(exportFilename(meeting, 'docx', "attachment; filename*=UTF-8''" + encodeURIComponent(serverName)), serverName)
  for (const header of ["attachment; filename*=UTF-8''%ZZ", 'attachment; filename="minutes-2.docx"',
    "attachment; filename*=UTF-8''unexpected.exe"]) {
    assert.equal(exportFilename(meeting, 'docx', header), '2026-12-01_AI 应用实践分享会筹备讨论.docx')
  }
})

test('遮罩命中排除对话框内空白、子元素及伸出弹窗的已打开小时面板', () => {
  const picker = { getBoundingClientRect: () => ({ left: 30, right: 130, top: 50, bottom: 110 }) }
  const dialog = { getBoundingClientRect: () => ({ left: 10, right: 100, top: 10, bottom: 70 }),
    querySelector: selector => selector === '.hour-panel:popover-open' ? picker : null }
  const press = (target, clientX, clientY) => isBackdropPointer(dialog, { target, clientX, clientY })
  assert.equal(press(dialog, 15, 20), false)
  assert.equal(press(picker, 110, 90), false)
  assert.equal(press(dialog, 110, 90), false)
  assert.equal(press(dialog, 135, 90), true)
  dialog.querySelector = () => null
  assert.equal(press(dialog, 110, 90), true)
})
