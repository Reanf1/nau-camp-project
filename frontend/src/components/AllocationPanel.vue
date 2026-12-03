<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { errorText } from '../api/client'
import { confirmAllocations, getAllocations, getConclusions, getTasks, listProjects, suggestAllocations } from '../api/stage2'
import type { AllocationOut, AllocationsOut, NewProject, ProjectOut } from '../types/stage2'
import { allocationDraft, applySuggestion, buildAllocations, chooseTarget, defaultTarget, itemKind, type AllocationDraft, type ProjectItems } from '../utils/allocations'
import { requestNumber } from '../utils/requestId'
import { ask } from '../utils/decisions'
import { namedOptions } from '../utils/selectOptions'
import ActionItemMeta from './ActionItemMeta.vue'
import AppSelect from './AppSelect.vue'
import ProjectEditDialog from './ProjectEditDialog.vue'
import ProjectItemFields from './ProjectItemFields.vue'
import ProjectSources from './ProjectSources.vue'

const props = defineProps<{ meetingId: number }>()
const emit = defineEmits<{ confirmed: [] }>()
const decisions = [{ value: 'assign_existing', label: '归入已有项目' }, { value: 'assign_new', label: '新建项目' },
  { value: 'unassign', label: '暂不归属' }] as const
const projects = ref<ProjectOut[]>([]), data = ref<AllocationsOut>(), choices = ref<Record<number, AllocationDraft>>({})
const original = ref<Record<number, string>>({}), suggested = ref(new Set<number>())
const items = ref<Record<number, ProjectItems>>({}), pending = new Map<number, Promise<ProjectItems>>()
const creating = ref<AllocationOut>(), error = ref(''), busy = ref(false), message = ref('')
const group = ref<NewProject>(), failedProject = ref<number>()
const requestId = requestNumber()
const changed = computed(() => (data.value?.allocations ?? []).map(r => r.minutes_item_id)
  .filter(id => JSON.stringify(choices.value[id]) !== original.value[id]))
function accept(value: AllocationsOut) {
  data.value = value
  choices.value = Object.fromEntries(value.allocations.map(row => [row.minutes_item_id, allocationDraft(row)]))
  original.value = Object.fromEntries(Object.entries(choices.value).map(([id, draft]) => [id, JSON.stringify(draft)]))
  suggested.value.clear()
}
async function fetchItems(id: number) {
  if (items.value[id]) return items.value[id]
  let work = pending.get(id)
  if (!work) {
    work = Promise.all([getTasks(id), getConclusions(id)]).then(([tasks, conclusions]) => ({ tasks, conclusions }))
    pending.set(id, work)
  }
  try { return items.value[id] = await work }
  finally { if (pending.get(id) === work) pending.delete(id) }
}
async function load(suggest = false) {
  if (busy.value) return
  if (changed.value.length && await ask({ title: '替换未提交的归属修改？', message: '当前填写的归属和条目内容会被替换。', accept: '继续' }) !== 'accept') return
  busy.value = true; error.value = ''; message.value = ''; failedProject.value = undefined
  try {
    // 建议响应的顶层目标是推荐值。GET 返回当前生效动作，并在 suggestion 中保留同一份建议。
    if (suggest) await suggestAllocations(props.meetingId)
    const [list, value] = await Promise.all([listProjects(), getAllocations(props.meetingId)])
    projects.value = list
    items.value = {}
    const ids = value.allocations.map(r => (suggest && r.suggestion ? r.suggestion.project_id : r.applied_project_id))
    await Promise.all([...new Set(ids)].map(id => id ? fetchItems(id) : undefined))
    accept(value)
    if (suggest) {
      for (const row of value.allocations) if (row.suggestion) recommend(row)
      message.value = '建议已填入，请核对后确认归属。'
    }
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
onMounted(() => load())
function recommend(row: AllocationOut) {
  const rec = row.suggestion
  if (!rec) return
  applySuggestion(row, choices.value[row.minutes_item_id], rec, rec.project_id ? items.value[rec.project_id] : undefined)
  suggested.value.add(row.minutes_item_id)
}
async function useSuggestion(row: AllocationOut) {
  busy.value = true; error.value = ''
  try {
    if (row.suggestion?.project_id) await fetchItems(row.suggestion.project_id)
    recommend(row)
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
function openGroup(row: AllocationOut) {
  const suggestion = row.suggestion
  if (suggestion?.draft_key && suggestion.proposed_new_project_name) {
    group.value = choices.value[row.minutes_item_id].newProject ?? { draft_key: suggestion.draft_key, name: suggestion.proposed_new_project_name }
  }
}
function prepareGroup(value: NewProject) {
  for (const row of data.value?.allocations ?? []) {
    if (row.suggestion?.draft_key !== value.draft_key) continue
    const d = choices.value[row.minutes_item_id]
    if (d.newProject?.draft_key !== value.draft_key) recommend(row)
    d.newProject = value
  }
  group.value = undefined
}
function changeDecision(row: AllocationOut, decision: AllocationDraft['decision']) {
  if (decision === 'assign_new') { creating.value = row; return }
  const draft = choices.value[row.minutes_item_id]
  draft.decision = decision
  draft.newProject = undefined
  if (decision === 'unassign') { draft.projectId = undefined; chooseTarget(draft, row, defaultTarget(row)) }
}
async function selectProject(row: AllocationOut, projectId?: number) {
  const draft = choices.value[row.minutes_item_id]
  if (projectId && projectId === row.applied_project_id) Object.assign(draft, allocationDraft(row))
  else {
    Object.assign(draft, { decision: 'assign_existing', projectId, newProject: undefined })
    chooseTarget(draft, row, defaultTarget(row))
  }
  if (projectId) await readSelectedItems(projectId)
}
async function readSelectedItems(projectId: number) {
  busy.value = true; error.value = ''; failedProject.value = undefined
  try { await fetchItems(projectId) }
  catch (cause) { error.value = errorText(cause); failedProject.value = projectId }
  finally { busy.value = false }
}
async function projectCreated(project: ProjectOut) {
  const row = creating.value
  creating.value = undefined
  projects.value = [...projects.value, project]
  if (row) await selectProject(row, project.id)
}
function options(row: AllocationOut, draft: AllocationDraft) {
  const list = draft.projectId ? items.value[draft.projectId] : undefined
  const action = row.item_type === 'action_item'
  const ownTask = row.applied_project_id === draft.projectId && row.target_action === 'create_task' ? row.applied_task_id : null
  const ownConclusion = row.applied_project_id === draft.projectId && row.target_action === 'create_conclusion' ? row.applied_conclusion_id : null
  const existing = action ? list?.tasks.find(t => t.id === ownTask) : list?.conclusions.find(c => c.id === ownConclusion)
  const label = existing ? '本事项已新建的' + (action ? '任务' : '结论') + '：' + ('task_code' in existing ? existing.task_code + ' · ' + existing.title : existing.conclusion_code + ' · ' + existing.content)
    : action ? '新建任务' : '新建结论'
  return [{ value: defaultTarget(row), label },
    ...(action ? [] : (list?.conclusions ?? []).map(c => ({ value: 'conclusion:' + c.id, label: '更新已有结论：' + c.conclusion_code + ' · ' + c.content }))),
    ...(list?.tasks ?? []).map(t => ({ value: 'task:' + t.id, label: '更新已有任务：' + t.task_code + ' · ' + t.title }))]
}
function selectTarget(row: AllocationOut, target: string) {
  const draft = choices.value[row.minutes_item_id], applied = allocationDraft(row)
  if (draft.projectId && draft.projectId === applied.projectId && applied.target === target) Object.assign(draft, applied)
  else chooseTarget(draft, row, target, draft.projectId ? items.value[draft.projectId] : undefined)
}
async function confirm() {
  if (!data.value || !changed.value.length || busy.value) return
  busy.value = true; error.value = ''; message.value = ''
  try {
    const body = buildAllocations(data.value, choices.value, changed.value)
    accept(await confirmAllocations(props.meetingId, { ...body, request_id: requestId(body) }))
    emit('confirmed')
    message.value = '归属已确认，项目中的任务和结论已更新。'
    items.value = {}
    projects.value = await listProjects()
    const ids = [...new Set(data.value.allocations.map(r => r.applied_project_id))]
    await Promise.all(ids.map(id => id ? fetchItems(id) : undefined))
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
</script>
<template>
  <section class="paper editor-section">
    <div class="section-head"><h2>事项归属</h2><button :disabled="busy" @click="load(true)">AI 识别归属建议</button></div>
    <p v-if="error" class="notice error" role="alert">{{ error }} <button v-if="failedProject" :disabled="busy" @click="readSelectedItems(failedProject)">重新读取项目条目</button><button v-else :disabled="busy" @click="load()">重新读取归属</button></p>
    <p v-else-if="message" class="notice success" role="status">{{ message }}</p>
    <fieldset v-if="data" :disabled="busy">
      <p v-if="!data.allocations.length" class="meta">当前纪要还没有可归属的正式结论或行动项。</p>
      <article v-for="row in data.allocations" :key="row.minutes_item_id" class="entry">
        <div class="section-head"><span class="tag">{{ row.item_type === 'action_item' ? '行动项' : '已确定结论' }}</span>
          <span v-if="suggested.has(row.minutes_item_id)" class="tag amber">已填入 AI 建议</span></div>
        <p class="read-content">{{ row.content }}</p>
        <ActionItemMeta v-if="row.item_type === 'action_item'" :item="{ ...row, status: row.item_status, due_time_display: row.due_time_display || row.due_date || row.due_date_raw }" />
        <ProjectSources :refs="row.source_refs" :meeting-id="meetingId" preserve-draft />
        <template v-for="draft in [choices[row.minutes_item_id]]" :key="row.minutes_item_id">
          <div class="form-grid allocation-fields">
            <label>归属决定<AppSelect label="归属决定" :model-value="draft.decision" :options="decisions" @update:model-value="changeDecision(row, $event)" /></label>
            <label v-if="draft.decision === 'assign_existing'">目标项目<AppSelect :model-value="draft.projectId" label="目标项目"
              :options="[{ value: undefined, label: '请选择项目', disabled: true }, ...namedOptions(projects)]" @update:model-value="selectProject(row, $event)" /></label>
            <label v-else-if="draft.newProject">新项目名称<input :value="draft.newProject.name" readonly /></label>
          </div>
          <div v-if="row.suggestion && (!suggested.has(row.minutes_item_id) || row.suggestion.draft_key)" class="toolbar-actions">
            <span v-if="row.suggestion.proposed_new_project_name">建议同组事项归入「{{ row.suggestion.proposed_new_project_name }}」</span>
            <button @click="row.suggestion.draft_key ? openGroup(row) : useSuggestion(row)">{{ row.suggestion.draft_key ? '创建并归入' : '采用归属建议' }}</button>
          </div>
          <template v-if="draft.decision !== 'unassign' && (draft.projectId || draft.newProject)">
            <p v-if="draft.newProject" class="meta">确认归属时，将为同组事项创建一个项目。</p>
            <p v-if="draft.newProject && projects.some(p => p.name === draft.newProject?.name)" class="notice amber">已有同名项目，请核对后选择是否归入已有项目。</p>
            <label>对应项目条目<AppSelect :model-value="draft.target" label="对应项目条目" :options="options(row, draft)" @update:model-value="selectTarget(row, $event)" /></label>
            <h3 class="fields-heading">对应字段编辑</h3><ProjectItemFields v-model="draft.fields" :kind="itemKind(draft.target)" />
          </template>
        </template>
      </article>
      <button v-if="data.allocations.length" class="primary" :disabled="!changed.length" @click="confirm">确认归属</button>
    </fieldset>
    <ProjectEditDialog v-if="creating || group" :projects="projects" :group="group" @saved="projectCreated" @prepared="prepareGroup" @close="creating = undefined; group = undefined" />
    <p v-if="busy" class="meta" role="status">正在处理事项归属…</p>
  </section>
</template>
