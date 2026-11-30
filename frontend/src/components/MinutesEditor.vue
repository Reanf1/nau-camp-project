<script setup lang="ts">
import { computed } from 'vue'
import type { Kind, Presence, Ref } from '../types/stage1'
import { newItem, type DraftItem, type MinutesDraft } from '../utils/minutesDraft'
import { ask } from '../utils/decisions'
import SourceChips from './SourceChips.vue'

const draft = defineModel<MinutesDraft>({ required: true })
defineProps<{ busy: boolean; canBind: boolean }>()
const emit = defineEmits<{ show: [source: Ref]; bind: [target: 'summary' | number] }>()
function addItem(kind: Kind) {
  const used = new Set(draft.value.rows.map(row => row.id))
  let localId = -1
  while (used.has(localId)) localId--
  draft.value.rows.push(newItem(kind, localId))
}
const kinds: { kind: Kind | 'review'; title: string; empty: string }[] = [
  { kind: 'conclusion', title: '已确定结论', empty: '暂无已确定结论' },
  { kind: 'question', title: '待确认议题', empty: '暂无待确认议题' },
  { kind: 'action_item', title: '行动项清单', empty: '暂无行动项' },
  { kind: 'review', title: '待核对区', empty: '' },
]
const labels = { conclusion: '结论', question: '议题', action_item: '行动项' }
const groups = computed(() => kinds.map(group => ({
  ...group, rows: draft.value.rows.filter(row => (row.evidence_status === 'needs_review' ? 'review' : row.item_type) === group.kind),
})).filter(group => group.kind !== 'review' || group.rows.length))

async function remove(row: DraftItem) {
  if (await ask({ title: '删除这条' + labels[row.item_type] + '？', message: '保存修改后，此条目将从纪要中移除。', accept: '确认删除', danger: true }) === 'accept') {
    draft.value.rows = draft.value.rows.filter(item => item.id !== row.id)
  }
}
const fieldValue = (event: Event) => (event.target as HTMLInputElement).value
function changeOwner(row: DraftItem, value: string) {
  row.owner = value || null
  row.owner_status = value ? 'explicit' : 'unmentioned'
}
function changeDate(row: DraftItem, value: string) {
  row.due_date = value || null
  row.due_date_status = value ? 'explicit' : row.due_date_raw ? 'tbd' : 'unmentioned'
}
function changeRaw(row: DraftItem, value: string) {
  row.due_date_raw = value || null
  if (!row.due_date) row.due_date_status = value ? 'tbd' : 'unmentioned'
}
function changePresence(row: DraftItem, field: 'owner' | 'due_date', value: Presence) {
  if (field === 'owner') {
    row.owner_status = value
    if (value !== 'explicit') row.owner = null
  } else {
    row.due_date_status = value
    if (value !== 'explicit') row.due_date = null
    if (value === 'unmentioned') row.due_date_raw = null
  }
}
</script>

<template>
  <fieldset class="editor paper" :disabled="busy">
    <section class="editor-section">
      <h2>会议摘要</h2>
      <textarea v-model="draft.summary" rows="4" aria-label="会议摘要"></textarea>
      <SourceChips :sources="draft.summary_source_refs" :can-bind="canBind" @show="emit('show', $event)"
        @bind="emit('bind', 'summary')" @remove="draft.summary_source_refs.splice($event, 1)" />
    </section>
    <section v-for="group in groups" :key="group.kind" class="editor-section" :class="{ 'review-section': group.kind === 'review' }">
      <div class="section-head"><h2>{{ group.title }} <span class="count">{{ group.rows.length }}</span></h2>
        <button v-if="group.kind !== 'review'" class="quiet" @click="addItem(group.kind)">＋ 添加{{ labels[group.kind] }}</button>
      </div>
      <p v-if="!group.rows.length" class="meta">{{ group.empty }}</p>
      <p v-if="group.kind === 'review'" class="meta">选择支持该条目的原句。保存后，已核实条目将移入对应栏目。</p>
      <article v-for="(row, index) in group.rows" :key="row.id" class="entry">
        <div class="section-head">
          <span class="entry-label">{{ labels[row.item_type] }} {{ index + 1 }}</span>
          <span v-if="row.review_hint" class="tag amber" :title="row.review_hint">建议优先检查</span>
          <button class="quiet delete" @click="remove(row)">删除</button>
        </div>
        <textarea v-model="row.content" :aria-label="labels[row.item_type] + (index + 1) + '内容'" rows="2" placeholder="输入条目内容"></textarea>
        <div v-if="row.item_type === 'action_item'" class="action-fields">
          <label>负责人<input :value="row.owner ?? ''" :placeholder="row.owner_status === 'tbd' ? '待确认' : '未提及'" @input="changeOwner(row, fieldValue($event))" /></label>
          <label>负责人标记<select :value="row.owner_status" @change="changePresence(row, 'owner', fieldValue($event) as Presence)">
            <option value="explicit">已明确</option><option value="tbd">待确认</option><option value="unmentioned">未提及</option>
          </select></label>
          <label>截止日期<input type="date" :value="row.due_date ?? ''" @input="changeDate(row, fieldValue($event))" /></label>
          <label>日期标记<select :value="row.due_date_status" @change="changePresence(row, 'due_date', fieldValue($event) as Presence)">
            <option value="explicit">已明确</option><option value="tbd">待确认</option><option value="unmentioned">未提及</option>
          </select></label>
          <label>截止时间原话<input :value="row.due_date_raw ?? ''" placeholder="如「下周五前」" @input="changeRaw(row, fieldValue($event))" /></label>
          <label>任务状态<select v-model="row.status"><option value="open">未完成</option><option value="done">已完成</option></select></label>
        </div>
        <SourceChips :sources="row.source_refs" :can-bind="canBind" @show="emit('show', $event)"
          @bind="emit('bind', row.id)" @remove="row.source_refs.splice($event, 1)" />
      </article>
    </section>
  </fieldset>
</template>
