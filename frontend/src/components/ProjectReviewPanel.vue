<script setup lang="ts">
import AppSelect from './AppSelect.vue'
import { requestNumber } from '../utils/requestId'
import { computed, onMounted, ref } from 'vue'
import { errorText } from '../api/client'
import { generateReview, getFacts, getHistory, getTasks, latestReview, resolveReview } from '../api/stage2'
import type { ChangeOut, FactOut, ReviewOut, TaskOut } from '../types/stage2'
import { changeLabels, decisionStates, proposedSnapshot, reviewStates } from '../utils/project'
import { buildDecisions, rowKey, type ReviewChoice } from '../utils/projectReview'
import ChangeDiff from './ChangeDiff.vue'
import ChangeFields from './ChangeFields.vue'
import ProjectSources from './ProjectSources.vue'

const props = defineProps<{ projectId: number; meetingId: number }>()
const emit = defineEmits<{ resolved: [] }>()
const review = ref<ReviewOut | null>(null), choices = ref<Record<string, ReviewChoice>>({})
const tasks = ref<TaskOut[]>([]), facts = ref<FactOut[]>([]), history = ref<ChangeOut[]>([])
const busy = ref(false), error = ref(''), message = ref(''), requestId = requestNumber()
const rows = computed(() => review.value ? [...review.value.task_changes, ...review.value.fact_changes] : [])
const count = computed(() => rows.value.filter(r => r.status === 'pending' && choices.value[rowKey(r)]?.decision).length)
function accept(value: ReviewOut | null) {
  review.value = value
  choices.value = Object.fromEntries(rows.value.map(r => [rowKey(r), { decision: '', override: {} }]))
}
async function entities() {
  const values = await Promise.all([getTasks(props.projectId), getFacts(props.projectId), getHistory(props.projectId)])
  ;[tasks.value, facts.value, history.value] = values
}
async function load(generate = false) {
  busy.value = true; error.value = ''; message.value = ''
  try {
    const [value] = await Promise.all([(generate ? generateReview : latestReview)(props.projectId, props.meetingId), entities()])
    accept(value)
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
onMounted(() => load())
function decisionOptions(row: ChangeOut) {
  const options: { value: ReviewChoice['decision']; label: string }[] = [{ value: '', label: '留待下次处理' }]
  if (row.target_task_id || row.target_fact_id || row.needs_target_selection) options.push({ value: 'apply_existing', label: '应用到已有目标' })
  if (row.change_type === 'create' || row.needs_target_selection) options.push({ value: 'create_new', label: '新建记录' })
  options.push({ value: 'reject', label: '拒绝这条建议' })
  return options
}
function before(row: ChangeOut): Record<string, unknown> | null {
  if (row.status !== 'pending') return row.before_snapshot
  const choice = choices.value[rowKey(row)]
  if (choice.decision === 'create_new') return null
  const id = choice.target ?? row.target_task_id ?? row.target_fact_id
  const candidate = row.candidates_json.find(c => c.id === id)
  if (candidate) return candidate
  const target = (row.entity_type === 'task' ? tasks.value : facts.value).find(t => t.id === id)
  return target ? { ...target } : null
}
function after(row: ChangeOut) {
  return row.status === 'pending' ? proposedSnapshot(row, before(row), choices.value[rowKey(row)].override, choices.value[rowKey(row)].decision === 'create_new')
    : row.after_snapshot ?? { ...row.proposed_payload }
}
function priorRefs(row: ChangeOut) {
  if (row.status !== 'pending' || row.change_type !== 'mark_conflict') return []
  const id = before(row)?.id
  return history.value.find(c => c.entity_type === 'fact' && c.target_fact_id === id && c.status === 'applied' && c.source_refs.length)?.source_refs ?? []
}
async function resolve() {
  if (!review.value || busy.value) return
  busy.value = true; error.value = ''; message.value = ''
  try {
    const body = buildDecisions(review.value, choices.value, facts.value)
    const value = await resolveReview(review.value.id, { ...body, request_id: requestId([review.value.id, body]) })
    accept(value); emit('resolved')
    message.value = '本次选择已保存。' + (value.status === 'partially_resolved' ? '可继续处理剩余建议。' : '')
    await entities()
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
</script>
<template>
  <section class="paper editor-section">
    <div class="section-head"><h2>项目更新比对</h2><div class="toolbar-actions">
      <span v-if="review" class="tag">{{ reviewStates[review.status] }}</span>
      <button :disabled="busy" @click="load(true)">{{ review ? '重新比对' : '生成比对建议' }}</button></div></div>
    <p v-if="busy" role="status" class="meta">正在读取或处理项目变更…</p>
    <p v-if="error" role="alert" class="notice error">{{ error }} <button :disabled="busy" @click="load()">重新读取批次</button></p>
    <p v-if="message" role="status" class="notice success">{{ message }}</p>
    <p v-if="!busy && !review" class="meta">生成比对建议后，可逐项核对并分次确认。</p>
    <p v-if="review?.status === 'stale'" class="notice amber">来源或项目已有更新，请重新比对。</p>
    <p v-if="review?.status === 'resolved' && !rows.length" class="meta">本次没有需要更新的任务或事实。</p>
    <fieldset :disabled="busy">
      <article v-for="row in rows" :key="rowKey(row)" class="entry">
        <div class="section-head"><h3>{{ row.entity_type === 'task' ? '任务' : '事实' }} · {{ changeLabels[row.change_type] || '变更' }}</h3><span class="tag">{{ decisionStates[row.status] }}</span></div>
        <p class="read-content">{{ row.change_reason }}</p>
        <p v-if="row.needs_target_selection && row.status === 'pending'" class="notice amber">有多个可能的目标，请核对下列候选记录。</p>
        <div v-if="row.status === 'pending'" class="form-grid">
          <label>本次决定<AppSelect v-model="choices[rowKey(row)].decision" label="本次决定" :options="decisionOptions(row)" /></label>
          <label v-if="row.needs_target_selection">候选目标<AppSelect v-model="choices[rowKey(row)].target" label="候选目标"
            :options="[{ value: undefined, label: '选择要更新的目标', disabled: true }, ...row.candidates_json.map(c => ({ value: Number(c.id), label: (c.task_code || c.fact_code) + ' · ' + c.title }))]"
            @change="choices[rowKey(row)].decision = 'apply_existing'" /></label>
        </div>
        <ChangeDiff :kind="row.entity_type" :before="before(row)" :after="after(row)" />
        <details v-if="row.status === 'pending' && choices[rowKey(row)].decision !== 'reject'"><summary>微调拟写入的字段</summary>
          <ChangeFields v-model="choices[rowKey(row)].override" :kind="row.entity_type" :base="{ ...before(row), ...row.proposed_payload }" :fixed-metric="!!before(row)?.metric_key" />
        </details>
        <template v-if="priorRefs(row).length"><p class="meta">原项目记录的出处</p><ProjectSources :refs="priorRefs(row)" :meeting-id="meetingId" /></template>
        <ProjectSources :refs="row.source_refs" :meeting-id="meetingId" />
      </article>
      <button v-if="rows.some(r => r.status === 'pending')" class="primary" :disabled="!count" @click="resolve">确认本次选择（{{ count }}）</button>
    </fieldset>
  </section>
</template>
