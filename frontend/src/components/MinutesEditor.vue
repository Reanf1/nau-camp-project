<script setup lang="ts">
import { taskLabel } from '../utils/project'
import ActionItemMeta from './ActionItemMeta.vue'
import AppSelect from './AppSelect.vue'
import { computed, nextTick, reactive, ref, watch } from 'vue'
import type { Kind, Ref as Source, RegenerateScope } from '../types/stage1'
import { beginItemEdit, confirmDraftEntry, confirmationNames, groupedRows, itemLabel, kindNames, newItem, summarySource, syncSummaryHeaders, type ActiveSource, type DraftItem, type MinutesDraft, type Target } from '../utils/minutesDraft'
import { summaryFragments } from '../utils/codepoint'
import { ask } from '../utils/decisions'
import SourceChips from './SourceChips.vue'

const draft = defineModel<MinutesDraft>({ required: true })
const props = defineProps<{ savedSummary: string; busy: boolean; canBind: boolean; active: ActiveSource | null; invalid?: Target; citedItem?: Target }>()
const emit = defineEmits<{
  show: [link: ActiveSource]; bind: [key: Target]; resetLink: [key: Target]
  corrected: [key: Target]; invalid: [key: Target]
}>()
const root = ref<HTMLFieldSetElement>()
// 每张卡保留进入编辑时的快照；取消一张卡不影响其他尚未保存的修改。
const undo = reactive(new Map<Target, () => void>())
const fresh = reactive(new Set<number>())
const groups = computed(() => groupedRows(draft.value))
const preview = ref<Source | null>(null)
const highlightedSummary = computed(() => summarySource(props.active, preview.value))
const fragments = computed(() => summaryFragments(draft.value.summary, highlightedSummary.value?.anchor_texts))
watch(() => draft.value, () => { undo.clear(); fresh.clear(); preview.value = null })

function rowFor(key: Target) { return draft.value.rows.find(row => row.id === key) }
function enter(key: Target) {
  if (undo.has(key)) return
  if (key === 'summary') {
    const text = draft.value.summary, refs = [...draft.value.summary_source_refs], saved = props.savedSummary
    undo.set(key, () => { draft.value.summary = syncSummaryHeaders(text, saved, props.savedSummary); draft.value.summary_source_refs = refs })
  } else {
    const row = rowFor(key)
    if (!row) return
    undo.set(key, beginItemEdit(draft.value, row, fresh))
  }
}
async function locate(key: Target) {
  enter(key)
  await nextTick()
  const input = root.value?.querySelector<HTMLTextAreaElement>('[data-content="' + key + '"]')
  input?.focus({ preventScroll: true })
  input?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}
// 局部生成后只结束被覆盖栏目的编辑，其余卡片仍可确认或撤销。
function finishRegeneratedSection(scope: Exclude<RegenerateScope, 'all'>) {
  if (scope === 'summary') {
    undo.delete('summary')
    preview.value = null
  } else {
    for (const key of undo.keys()) if (key !== 'summary') undo.delete(key)
    fresh.clear()
  }
}
function revealItem(key: Target) {
  root.value?.querySelector(`[data-minute-id="${key}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}
defineExpose({ locate, revealItem, finishRegeneratedSection })
function add(kind: Kind, pending: boolean) {
  let key = -1
  while (rowFor(key)) key--
  draft.value.rows.push(newItem(kind, key, pending))
  fresh.add(key)
  void locate(key)
}
function reset(key: Target) {
  undo.delete(key)
  if (key === 'summary') preview.value = null
  emit('corrected', key)
  emit('resetLink', key)
}
function confirm(key: Target, asPending = false) {
  if (!confirmDraftEntry(draft.value, key, fresh, asPending)) { emit('invalid', key); return }
  reset(key)
}
function cancel(key: Target) {
  undo.get(key)?.()
  reset(key)
}
async function remove(row: DraftItem) {
  if (await ask({ title: '删除这条' + itemLabel(row) + '？', message: '点击「保存修改」后，这张卡片会从纪要中删除。', accept: '确认删除', danger: true }) !== 'accept') return
  draft.value.rows = draft.value.rows.filter(item => item.id !== row.id)
  reset(row.id)
}
function sources(key: Target) {
  return key === 'summary' ? draft.value.summary_source_refs : rowFor(key)!.source_refs
}
function jump(target: Target, index: number) {
  preview.value = null
  emit('show', { target, index, source: sources(target)[index] })
}
function unpreview(index: number) {
  if (preview.value === draft.value.summary_source_refs[index]) preview.value = null
}
function unlink(key: Target, index: number) {
  if (key === 'summary') preview.value = null
  sources(key).splice(index, 1)
  emit('resetLink', key)
}
const nullableValue = (event: Event) => (event.target as HTMLInputElement).value || null
</script>

<template>
  <fieldset ref="root" class="editor paper" :disabled="busy">
    <section class="editor-section" data-minute-id="summary" :class="{ 'active-entry': citedItem === 'summary', 'summary-fallback': highlightedSummary && (undo.has('summary') || !fragments.some(part => part.marked)) }">
      <div class="section-head"><h2>会议摘要</h2>
        <div class="entry-actions">
          <template v-if="undo.has('summary')">
            <button class="quiet" @click="cancel('summary')">取消</button>
            <button @click="confirm('summary')">确认</button>
          </template>
          <button v-else class="quiet" @click="locate('summary')">编辑</button>
        </div>
      </div>
      <textarea v-if="undo.has('summary')" v-model="draft.summary" data-content="summary" rows="6" aria-label="会议摘要"
        :aria-invalid="invalid === 'summary'" @input="draft.summary.trim() && emit('corrected', 'summary')"></textarea>
      <p v-else class="read-content"><template v-for="(part, i) in fragments" :key="i"><mark v-if="part.marked">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p>
      <SourceChips :sources="draft.summary_source_refs" :can-bind="canBind" :editing="undo.has('summary')"
        :active-index="active?.target === 'summary' ? active.index : undefined" @show="jump('summary', $event)"
        @preview="index => preview = draft.summary_source_refs[index]" @unpreview="unpreview"
        @bind="emit('bind', 'summary')" @remove="unlink('summary', $event)" />
    </section>
    <section v-for="group in groups" :key="group.key" class="editor-section" :class="{ 'review-section': group.key === 'pending_items' }">
      <div class="section-head"><h2>{{ group.title }} <span class="count">{{ group.rows.length }}</span></h2>
        <div class="entry-actions">
          <button v-for="kind in group.add" :key="kind" class="quiet" @click="add(kind, group.key === 'pending_items')">＋ 添加{{ group.key === 'pending_items' ? '待确认' : '' }}{{ kindNames[kind] }}</button>
        </div>
      </div>
      <p v-if="!group.rows.length" class="meta">暂无{{ group.title === '行动项清单' ? '行动项' : group.title }}</p>
      <article v-for="(row, index) in group.rows" :key="row.id" :data-minute-id="row.id" class="entry"
        :class="[group.key === 'pending_items' ? 'entry-pending' : row.item_type === 'action_item' ? 'entry-task' : 'entry-conclusion', { 'active-entry': active?.target === row.id || citedItem === row.id }]">
        <div class="section-head">
          <div class="badges">
            <span :class="group.key === 'pending_items' ? ['tag', 'pending-' + row.item_type] : 'entry-label'">{{ itemLabel(row) }} {{ index + 1 }}</span>
            <span class="tag" :class="row.confidence >= 85 ? 'high-confidence' : 'amber'">置信度 {{ row.confidence }}%</span>
            <span class="tag confirmation">{{ confirmationNames[row.confirmation_source] }}</span>
            <span v-if="row.review_hint" class="tag amber" :title="row.review_hint">建议优先检查</span>
          </div>
          <div class="entry-actions">
            <template v-if="undo.has(row.id)">
              <button v-if="!fresh.has(row.id)" class="quiet delete" @click="remove(row)">删除</button>
              <button class="quiet" @click="cancel(row.id)">取消</button>
              <button v-if="!fresh.has(row.id)" @click="confirm(row.id, true)">{{ row.confirmation_source === 'unconfirmed' ? '保留待确认' : '退回待确认' }}</button>
            </template>
            <button v-else class="quiet" @click="locate(row.id)">编辑</button>
            <button v-if="undo.has(row.id) || row.confirmation_source !== 'manual_confirmed'" @click="confirm(row.id)">确认</button>
          </div>
        </div>
        <template v-if="undo.has(row.id)">
          <textarea v-model="row.content" :data-content="row.id" :aria-label="itemLabel(row) + ' ' + (index + 1) + ' 内容'" rows="2"
            :aria-invalid="invalid === row.id" @input="row.content.trim() && emit('corrected', row.id)" placeholder="输入条目内容"></textarea>
          <div v-if="row.item_type === 'action_item'" class="action-fields">
            <label>负责人<input :value="row.owner ?? ''" placeholder="未提及" @input="row.owner = nullableValue($event)" /></label>
            <label>截止时间<input :value="row.due_time_display ?? ''" placeholder="如 2026-12-03 20:00" @input="row.due_time_display = nullableValue($event)" /></label>
            <label>任务状态<AppSelect v-model="row.status" label="任务状态" :options="[
              { value: row.status === 'todo' ? 'todo' : 'open', label: '未完成' }, { value: 'in_progress', label: '进行中' },
              { value: 'done', label: '已完成' }, { value: 'cancelled', label: '已取消' }]" /></label>
          </div>
        </template>
        <template v-else>
          <p class="read-content">{{ row.content }}</p>
          <ActionItemMeta v-if="row.item_type === 'action_item'" :item="row" />
        </template>
        <div v-if="row.project_sync && row.confirmation_source !== 'unconfirmed'" class="sync-strip">
          <RouterLink :to="'/projects/' + row.project_sync.project_id">
            <template v-if="row.project_sync.entity_type === 'task'">项目同步 · 来自「{{ row.project_sync.project_name }}」（{{ row.project_sync.task_code }}）</template>
            <template v-else>项目最新状态 · 来自「{{ row.project_sync.project_name }}」（{{ row.project_sync.conclusion_code || row.project_sync.fact_code }}）：{{ row.project_sync.current_value }}</template>
          </RouterLink>
          <p v-if="row.project_sync.entity_type === 'task'">项目任务状态：{{ taskLabel(row.project_sync.status) }}</p>
          <p v-if="row.project_sync.progress_note">最新进展：{{ row.project_sync.progress_note }}</p>
          <p v-if="row.project_sync.conflict_notes" class="meta">{{ row.project_sync.status === 'conflict' ? '存在冲突' : '补充说明' }}：{{ row.project_sync.conflict_notes }}</p>
        </div>
        <SourceChips :sources="row.source_refs" :can-bind="canBind" :editing="undo.has(row.id)"
          :active-index="active?.target === row.id ? active.index : undefined" @show="jump(row.id, $event)"
          @bind="emit('bind', row.id)" @remove="unlink(row.id, $event)" />
      </article>
    </section>
  </fieldset>
</template>
