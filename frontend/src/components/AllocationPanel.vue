<script setup lang="ts">
import ProgressBar from './ProgressBar.vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, watchSyncEffect } from 'vue'
import { ApiError, errorText, projectNameErrorText } from '../api/client'
import { confirmAllocations, getAllocations, getConclusions, getTasks, listProjects, suggestAllocations } from '../api/stage2'
import type { AllocationOut, AllocationsOut, NewProject, ProjectDetail, ProjectOut } from '../types/stage2'
import {
  allocationDraft, allocationProjectIssue, applySuggestion, buildAllocations, chooseTarget, defaultAction,
  isUpdate, itemKind, refreshTarget, targetItem, writeOptions, type AllocationDraft, type ProjectItems, type WriteAction,
} from '../utils/allocations'
import { newRequestId, requestNumber } from '../utils/requestId'
import { scrollToTop } from '../utils/navigation'
import { ask } from '../utils/decisions'
import { namedOptions } from '../utils/selectOptions'
import TaskDetails from './TaskDetails.vue'
import ActionItemMeta from './ActionItemMeta.vue'
import { useBackgroundTask } from '../utils/backgroundTasks'
import StaleItems from './StaleItems.vue'
import AppSelect from './AppSelect.vue'
import ProjectItemFields from './ProjectItemFields.vue'
import ProjectSources from './ProjectSources.vue'

const props = defineProps<{ meetingId: number; taskId?: number; revision?: number }>()
const emit = defineEmits<{ confirmed: []; reviewed: [] }>()
const tracker = useBackgroundTask('allocation_suggest', props.meetingId)
const suggesting = ref(false)
let openedTask: number | undefined
let alive = true
onBeforeUnmount(() => { alive = false })
const decisions = [{ value: 'assign_existing', label: '归入已有项目' }, { value: 'assign_new', label: '新建项目' },
  { value: 'unassign', label: '暂不归属' }] as const
const projects = ref<ProjectOut[]>([]), data = ref<AllocationsOut>(), choices = ref<Record<number, AllocationDraft>>({})
const original = ref<Record<number, string>>({}), suggested = ref(new Set<number>())
const items = ref<Record<number, ProjectItems>>({}), pending = new Map<number, Promise<ProjectItems>>()
const error = ref(''), busy = ref(false), message = ref('')
const confirmedMessage = '事项归属已确认。'
const failedProject = ref<number>(), reloadNeeded = ref(false), attempted = ref(false), editingName = ref<number>()
const conflict = ref(false)
const form = ref<HTMLFieldSetElement>(), errorBanner = ref<HTMLElement>()
const requestId = requestNumber()
const rows = computed(() => data.value?.allocations ?? [])
const rowIds = computed(() => rows.value.map(row => row.minutes_item_id))
const changed = computed(() => rowIds.value.filter(id => choices.value[id] && differs(id, choices.value[id])))
const reviewed = ref(new Set<number>())
const dirty = computed(() => changed.value.length > 0 || reviewed.value.size > 0)
watchSyncEffect(() => {
  if (message.value === confirmedMessage && dirty.value) message.value = ''
})
// 来源变更须逐条勾选。首次「暂不归属」仍只在用户点击确认归属时提交。
const eligible = computed(() => rows.value.filter(row => !row.needs_resync || reviewed.value.has(row.minutes_item_id)))
const confirmable = computed(() => {
  const edits = new Set(changed.value)
  return eligible.value.filter(row => row.needs_resync || row.confirmed_at == null || edits.has(row.minutes_item_id))
    .map(row => row.minutes_item_id)
})
const ready = computed(() => rowIds.value.every(id => !!choices.value[id]))
// 从仍有事项引用的草稿生成选项，最后一条事项离开时自然移除。
const newProjects = computed(() => {
  const groups = new Map<string, NewProject>()
  for (const draft of Object.values(choices.value)) {
    if (draft?.newProject) groups.set(draft.newProject.draft_key, draft.newProject)
  }
  return groups
})
const projectOptions = computed(() => [
  { value: undefined, label: '请选择项目', disabled: true }, ...namedOptions(projects.value),
  ...Array.from(newProjects.value, ([value, p]) => ({ value, label: (p.name.trim() || '未命名新项目') + '（待新建）' })),
])
const projectIssue = computed(() => conflict.value ? undefined : allocationProjectIssue(
  eligible.value, choices.value, projects.value, newProjects.value.values(), attempted.value, editingName.value,
))

function differs(id: number, draft: AllocationDraft) {
  return JSON.stringify(draft) !== original.value[id]
}
function retainedDrafts(ids: Iterable<number>) {
  const retained = new Map<number, AllocationDraft>()
  for (const id of ids) {
    const draft = choices.value[id]
    if (draft) retained.set(id, draft)
  }
  return retained
}
function accept(value: AllocationsOut, retained = new Map<number, AllocationDraft>()) {
  data.value = value
  reviewed.value.clear()
  choices.value = Object.fromEntries(value.allocations.map(row => [row.minutes_item_id, allocationDraft(row)]))
  original.value = Object.fromEntries(Object.entries(choices.value).map(([id, draft]) => [id, JSON.stringify(draft)]))
  for (const [id, draft] of retained) {
    const current = choices.value[id]
    if (!current || (current.decision === 'unassign' && draft.decision === 'unassign')) continue
    refreshTarget(draft, items.value)
    choices.value[id] = draft
  }
  suggested.value = new Set([...suggested.value].filter(id => retained.has(id) && choices.value[id]))
  conflict.value = false
  attempted.value = false
  editingName.value = undefined
}
async function fetchItems(id: number) {
  let work = pending.get(id)
  if (!work) {
    work = Promise.all([getTasks(id), getConclusions(id)]).then(([tasks, conclusions]) => ({ tasks, conclusions }))
    pending.set(id, work)
  }
  try {
    return await work
  } finally {
    if (pending.get(id) === work) pending.delete(id)
  }
}
async function loadProjectItems(ids: Iterable<number | null | undefined>) {
  // 各项目都读完再替换，避免刷新失败时混用新旧版本。
  const projects = [...new Set(ids)].filter((id): id is number => id != null)
  return Object.fromEntries(await Promise.all(projects.map(async id => [id, await fetchItems(id)] as const)))
}

function clearFeedback() {
  error.value = ''
  message.value = ''
  failedProject.value = undefined
  reloadNeeded.value = false
}

function fillSuggestions(value: AllocationsOut, response: AllocationsOut, recommendations: Map<number, AllocationOut['suggestion']>) {
  if (response.minutes_revision !== value.minutes_revision || response.allocation_revision !== value.allocation_revision) {
    message.value = '会议事项已更新，请重新识别建议。'
    return
  }
  const groups = new Map<string, NewProject>()
  for (const row of value.allocations) {
    const rec = recommendations.get(row.minutes_item_id)
    if (!rec) continue
    const entries = rec.project_id ? items.value[rec.project_id] : undefined
    if (rec.project_id && !entries) continue
    const draft = choices.value[row.minutes_item_id]
    if (draft && applySuggestion(row, draft, rec, entries, groups)) {
      suggested.value.add(row.minutes_item_id)
    }
  }
  message.value = suggested.value.size ? '建议已填入，请核对后确认归属。' : '没有明确的归属建议，可手动选择。'
}

async function load(suggest = false, taskId?: number) {
  if (busy.value) return
  const reviewing = conflict.value && !suggest && !taskId
  const retained = retainedDrafts(reviewing ? changed.value : [])
  if (!reviewing && dirty.value && await ask({ title: '替换未提交的归属修改？', message: '当前填写的归属和条目内容会被替换。', accept: '继续' }) !== 'accept') return
  clearFeedback()
  busy.value = true
  suggesting.value = !!(suggest || taskId)
  tracker.resetProgress()
  let reading = !suggesting.value
  try {
    // 初次读取只显示已确认结果；主动识别后才把本次响应中的建议填入同版本草稿。
    let response: AllocationsOut | undefined, receiptId = taskId
    if (suggest || taskId) {
      try {
        const task = taskId || await suggestAllocations(props.meetingId)
        receiptId = typeof task === 'number' ? task : task.id
        openedTask = props.taskId || receiptId
        response = await tracker.follow(task)
      } catch (cause) {
        // 从失败任务进入也要展示现行事项，让用户能继续手工归属。
        if (data.value) throw cause
        error.value = errorText(cause)
      }
    }
    if (!alive) return
    reading = true
    const [list, value] = await Promise.all([listProjects(), getAllocations(props.meetingId)])
    const recommendations = new Map(response?.allocations.map(r => [r.minutes_item_id, r.suggestion]))
    if (!alive) return
    const available = new Set(list.map(project => project.id))
    const ids = value.allocations.map(row => row.applied_project_id)
    const draftIds = [
      ...Array.from(retained.values(), draft => draft.projectId),
      ...Array.from(recommendations.values(), rec => rec?.project_id),
    ]
    for (const id of draftIds) if (id != null && available.has(id)) ids.push(id)
    const entries = await loadProjectItems(ids)
    if (!alive) return
    const types = new Map(value.allocations.map(row => [row.minutes_item_id, row.item_type]))
    const removed = rows.value.filter(row => retained.has(row.minutes_item_id) && types.get(row.minutes_item_id) !== row.item_type)
    if (removed.length) {
      if (await ask({ title: '部分事项已移除或更改类型', message: '这些事项的归属修改无法直接沿用。是否放弃这些修改，保留其余草稿？',
        accept: '放弃这些事项的修改', cancel: '保留全部草稿' }) !== 'accept') {
        error.value = '已保留全部草稿，请核对已移除或更改类型的事项。'
        reloadNeeded.value = true
        return
      }
      // 主行被移除后，组内保留下来的事项仍可编辑新项目名称。
      for (const row of removed) {
        releaseProject(row)
        retained.delete(row.minutes_item_id)
      }
    }
    projects.value = list
    items.value = entries
    accept(value, retained)
    if (reviewing) {
      message.value = '已读取最新归属和项目条目，请核对保留的草稿后再确认。'
      if (props.revision !== value.minutes_revision) emit('reviewed')
    }
    if (receiptId && response) tracker.forget(receiptId)
    if (response) fillSuggestions(value, response, recommendations)
  } catch (cause) {
    error.value = errorText(cause)
    reloadNeeded.value = reading || isConflict(cause)
  } finally {
    busy.value = false
    suggesting.value = false
  }
}
onMounted(() => {
  openedTask = props.taskId || tracker.pending()
  void load(false, openedTask)
})
// 用户快速离开再返回时，入队回执可能晚于本页首次读取，等表单空闲再接回任务。
watch([() => props.taskId || tracker.pending(), busy], ([id, working]) => {
  if (id && !working && !conflict.value && openedTask !== id && (props.taskId || !dirty.value)) {
    openedTask = id
    void load(false, id)
  }
})
// 纪要保存时，旧归属可能还在读取。等当前操作结束再核对，避免旧结果挡住刷新。
let revisionPending = false
watch([() => props.revision, busy], ([revision, working], [previous]) => {
  if (revision !== previous) revisionPending = true
  if (working || !revisionPending) return
  revisionPending = false
  if (revision === data.value?.minutes_revision) return
  if (dirty.value) {
    conflict.value = true
    reloadNeeded.value = true
    error.value = '会议纪要已更新，请重新读取归属并核对当前修改。'
  } else {
    data.value = undefined
    void load()
  }
})
async function refreshStale(updated?: ProjectDetail) {
  const previous = data.value
  if (!previous) return
  if (updated) emit('confirmed')
  else emit('reviewed')
  if (!dirty.value) {
    await load()
    return
  }
  // 处置旧条目后保留已编辑目标的版本，确认冲突时再由用户主动读取台账。
  busy.value = true
  try {
    const fresh = await getAllocations(props.meetingId)
    previous.stale_items = fresh.stale_items
    if (fresh.minutes_revision !== previous.minutes_revision || fresh.allocation_revision !== previous.allocation_revision + 1) return
    const current = new Map(fresh.allocations.map(row => [row.minutes_item_id, row]))
    for (const id of [...changed.value, ...reviewed.value]) {
      const row = current.get(id)
      if (!row || differs(id, allocationDraft(row))) return
    }
    previous.allocation_revision = fresh.allocation_revision
  } catch (cause) {
    // 读取失败后仍按核对流程重读，避免让用户先放弃未提交的归属。
    conflict.value = true
    error.value = errorText(cause)
    reloadNeeded.value = true
  } finally {
    busy.value = false
  }
}
function isConflict(cause: unknown) {
  return cause instanceof ApiError && [40901, 40903].includes(cause.code)
}
function releaseProject(row: AllocationOut) {
  const id = row.minutes_item_id, draft = choices.value[id]
  if (!draft) return
  suggested.value.delete(id)
  const group = draft.newProject
  draft.newProject = undefined
  if (!group || draft.decision !== 'assign_new') return draft
  // 主行离开时按页面顺序接棒，保留接棒行已经编辑的任务或结论。
  const index = rowIds.value.indexOf(id)
  const sameGroup = (key: number) => choices.value[key]?.newProject?.draft_key === group.draft_key
  const next = rowIds.value.slice(index + 1).find(sameGroup) ?? rowIds.value.find(sameGroup)
  const successor = next && choices.value[next]
  if (successor) successor.decision = 'assign_new'
  return draft
}
function changeDecision(row: AllocationOut, decision: AllocationDraft['decision']) {
  const draft = releaseProject(row)
  if (!draft) return
  draft.decision = decision
  draft.projectId = undefined
  if (decision === 'assign_new') draft.newProject = { draft_key: newRequestId(), name: '' }
  chooseTarget(draft, row, defaultAction(row))
}
async function selectProject(row: AllocationOut, target?: number | string) {
  const projectId = typeof target === 'number' ? target : undefined
  const newProject = typeof target === 'string' ? newProjects.value.get(target) : undefined
  const draft = releaseProject(row)
  if (!draft) return
  if (projectId && projectId === row.applied_project_id) Object.assign(draft, allocationDraft(row))
  else {
    Object.assign(draft, { decision: 'assign_existing', projectId, newProject })
    chooseTarget(draft, row, defaultAction(row))
  }
  if (projectId) await readSelectedItems(projectId)
}
async function readSelectedItems(projectId: number) {
  busy.value = true
  error.value = ''
  failedProject.value = undefined
  try {
    items.value[projectId] ??= await fetchItems(projectId)
  } catch (cause) {
    error.value = errorText(cause)
    failedProject.value = projectId
  } finally {
    busy.value = false
  }
}
function targetOptions(draft: AllocationDraft) {
  const list = draft.projectId ? items.value[draft.projectId] : undefined
  const task = draft.action === 'update_task'
  const entries = task ? list?.tasks.map(t => ({ value: t.id, label: t.task_code + ' · ' + t.title }))
    : list?.conclusions.map(c => ({ value: c.id, label: c.conclusion_code + ' · ' + c.content }))
  const kind = task ? '任务' : '结论'
  return entries?.length ? entries : [{ value: undefined, label: '该项目暂无已有' + kind, disabled: true }]
}
function linkedCode(row: AllocationOut, draft: AllocationDraft) {
  if (!draft.projectId || draft.projectId !== row.applied_project_id || draft.action !== row.target_action) return
  const list = items.value[draft.projectId]
  if (draft.action === 'create_task') return list?.tasks.find(t => t.id === row.applied_task_id)?.task_code
  if (draft.action === 'create_conclusion') return list?.conclusions.find(c => c.id === row.applied_conclusion_id)?.conclusion_code
}
function selectTarget(row: AllocationOut, action: WriteAction, targetId?: number) {
  suggested.value.delete(row.minutes_item_id)
  const draft = choices.value[row.minutes_item_id]
  if (!draft) return
  const applied = allocationDraft(row)
  if (draft.projectId && draft.projectId === applied.projectId && applied.action === action && applied.targetId === targetId) Object.assign(draft, applied)
  else chooseTarget(draft, row, action, targetId, draft.projectId ? items.value[draft.projectId] : undefined)
}
async function revealError(focusBanner = true) {
  await nextTick()
  const field = projectIssue.value && form.value?.querySelector(`[data-project-for="${projectIssue.value.id}"]`)
  if (field) {
    field.querySelector<HTMLElement>('input,button')?.focus({ preventScroll: true })
    field.scrollIntoView({ block: 'center', behavior: 'smooth' })
  } else if (focusBanner && errorBanner.value) {
    errorBanner.value.focus({ preventScroll: true })
    errorBanner.value.scrollIntoView({ block: 'center', behavior: 'smooth' })
  } else scrollToTop()
}
async function refreshConfirmedProjects(confirmed: AllocationsOut, retained: Map<number, AllocationDraft>) {
  try {
    const list = await listProjects()
    const entries = await loadProjectItems([...confirmed.allocations.map(row => row.applied_project_id),
      ...Array.from(retained.values(), draft => draft.projectId)])
    if (!alive || data.value !== confirmed) return
    projects.value = list
    items.value = entries
    for (const draft of retained.values()) refreshTarget(draft, entries)
  } catch (cause) {
    if (!alive || data.value !== confirmed) return
    error.value = '归属已保存，列表刷新失败。' + errorText(cause)
    if (retained.size) conflict.value = true
    reloadNeeded.value = true
  }
}
// 共建项目只创建一次。未核对的草稿换用实际项目，仍由用户逐条确认。
function linkCreatedProjects(result: AllocationsOut, retained: Map<number, AllocationDraft>) {
  const projects = new Map<string, number>()
  for (const { minutes_item_id: id, applied_project_id: projectId } of result.allocations) {
    const key = choices.value[id]?.newProject?.draft_key
    if (key && projectId && !retained.has(id)) projects.set(key, projectId)
  }
  for (const draft of retained.values()) {
    const projectId = draft.newProject && projects.get(draft.newProject.draft_key)
    if (projectId) Object.assign(draft, { decision: 'assign_existing', projectId, newProject: undefined })
  }
}
async function confirm(leaving = false) {
  if (busy.value || !data.value || !ready.value || conflict.value) return false
  const edits = new Set(changed.value)
  const ids = leaving ? confirmable.value.filter(id => edits.has(id) || reviewed.value.has(id)) : confirmable.value
  for (const id of ids) edits.delete(id)
  // 本次未勾选的行不写入。局部保存后继续编辑，离开时不能静默丢弃这些草稿。
  const retained = retainedDrafts(edits)
  if (leaving && retained.size) {
    error.value = '还有修改过的事项未核对，请逐条核对后再保存。'
    return false
  }
  if (!ids.length) return true
  clearFeedback()
  attempted.value = true
  if (projectIssue.value) {
    await revealError()
    return false
  }
  busy.value = true
  try {
    const body = buildAllocations(data.value, choices.value, ids, items.value)
    const result = await confirmAllocations(props.meetingId, { ...body, request_id: requestId(body) })
    if (retained.size && body.new_projects?.length) linkCreatedProjects(result, retained)
    accept(result, retained)
    emit('confirmed')
    if (rows.value.some(row => row.needs_resync)) message.value = '本次归属已保存。其余有变化的事项仍需逐条核对。'
    else if (!confirmable.value.length) message.value = confirmedMessage
    scrollToTop()
    const refreshing = refreshConfirmedProjects(data.value, retained)
    if (!leaving) await refreshing
    return true
  } catch (cause) {
    conflict.value = isConflict(cause)
    error.value = conflict.value ? '会议事项或项目条目已在其他地方更新。归属草稿已保留，请读取最新内容后核对。' : projectNameErrorText(cause)
    reloadNeeded.value = conflict.value
    await revealError(false)
    return false
  } finally {
    busy.value = false
  }
}
defineExpose({ dirty, busy: computed(() => busy.value && !suggesting.value), save: () => confirm(true), revealError })
</script>
<template>
  <section class="paper editor-section">
    <div class="section-head"><h2>事项归属</h2><button :disabled="busy || conflict" @click="load(true)">AI 识别归属建议</button></div>
    <ProgressBar v-if="suggesting" :label="tracker.progress.value || '正在分析事项归属'" :task="tracker.currentTask.value" />
    <StaleItems :items="data?.stale_items ?? []" :disabled="busy || conflict" @refresh="refreshStale" />
    <p v-if="error && !projectIssue" ref="errorBanner" tabindex="-1" class="notice error" role="alert">{{ error }} <button v-if="failedProject" :disabled="busy" @click="readSelectedItems(failedProject)">重新读取项目条目</button><button v-else-if="reloadNeeded" :disabled="busy" @click="load()">{{ conflict ? '读取最新归属和项目条目' : '重新读取归属' }}</button></p>
    <p v-else-if="message && !projectIssue" class="notice success" role="status">{{ message }}</p>
    <fieldset v-if="data" ref="form" :disabled="busy || conflict">
      <p v-if="!data.allocations.length" class="meta">当前纪要还没有可归属的正式结论或行动项。</p>
      <article v-for="row in data.allocations" :key="row.minutes_item_id" class="entry" :class="row.item_type === 'action_item' ? 'entry-task' : 'entry-conclusion'">
        <div class="section-head"><span class="tag">{{ row.item_type === 'action_item' ? '行动项' : '已确定结论' }}</span>
          <span v-if="row.needs_resync" class="tag amber">纪要事项已修改，请核对归属</span>
          <span v-if="suggested.has(row.minutes_item_id)" class="tag amber">已填入 AI 建议</span></div>
        <p class="read-content">{{ row.content }}</p>
        <ActionItemMeta v-if="row.item_type === 'action_item'" :item="{ ...row, status: row.item_status, due_time_display: row.due_time_display || row.due_date || row.due_date_raw }" />
        <ProjectSources :item-id="row.minutes_item_id" :refs="row.source_refs" :meeting-id="meetingId" inline />
        <template v-for="draft in [choices[row.minutes_item_id]]" :key="row.minutes_item_id">
          <div v-if="draft" class="form-grid allocation-fields allocation-start">
            <label>归属决定<AppSelect label="归属决定" :model-value="draft.decision" :options="decisions" @update:model-value="changeDecision(row, $event)" /></label>
            <label v-if="draft.decision !== 'unassign'" :data-project-for="row.minutes_item_id">
              <template v-if="draft.decision === 'assign_new' && draft.newProject">新项目名称<input v-model="draft.newProject.name" required maxlength="255"
                :aria-invalid="projectIssue?.id === row.minutes_item_id || undefined" :aria-describedby="projectIssue?.id === row.minutes_item_id ? 'project-error-' + row.minutes_item_id : undefined"
                @input="editingName = row.minutes_item_id" /></template>
              <template v-else>目标项目<AppSelect :model-value="draft.newProject?.draft_key ?? draft.projectId" label="目标项目"
                :invalid="projectIssue?.id === row.minutes_item_id" :described-by="projectIssue?.id === row.minutes_item_id ? 'project-error-' + row.minutes_item_id : undefined"
                :options="projectOptions" @update:model-value="selectProject(row, $event)" /></template>
              <span v-if="projectIssue?.id === row.minutes_item_id" :id="'project-error-' + row.minutes_item_id" class="field-error" role="alert">{{ projectIssue.text }}</span></label>
          </div>
          <template v-if="draft && draft.decision !== 'unassign' && (draft.projectId || draft.newProject)">
            <div class="form-grid allocation-fields">
              <label>写入方式<AppSelect :model-value="draft.action" label="写入方式" :options="writeOptions(row, draft)" @update:model-value="selectTarget(row, $event)" /></label>
              <label v-if="isUpdate(draft.action)">{{ draft.action === 'update_task' ? '目标任务' : '目标结论' }}<AppSelect :model-value="draft.targetId"
                :label="draft.action === 'update_task' ? '目标任务' : '目标结论'" :placeholder="draft.action === 'update_task' ? '请选择目标任务' : '请选择目标结论'"
                :options="targetOptions(draft)" @update:model-value="selectTarget(row, draft.action, $event)" /></label>
            </div>
            <p v-if="linkedCode(row, draft)" class="meta">当前关联：{{ linkedCode(row, draft) }}</p>
            <template v-if="!isUpdate(draft.action) || draft.targetId">
              <template v-for="original in [targetItem(draft, items)]" :key="draft.targetId">
                <section v-if="original" class="allocation-original">
                  <template v-if="'task_code' in original"><h4>原有任务 · {{ original.task_code }}</h4><p>{{ original.title }}</p>
                    <TaskDetails :task="original" /><p v-if="!original.progress_note" class="meta">进展说明：未填写</p></template>
                  <template v-else><h4>原有结论 · {{ original.conclusion_code }}</h4><p>{{ original.content }}</p>
                    <p class="meta">补充说明：{{ original.note || '未填写' }}</p></template>
                </section>
              </template>
              <h4 class="fields-heading">{{ isUpdate(draft.action) ? (draft.action === 'update_task' ? '更新后任务' : '更新后结论') : (draft.action === 'create_task' ? '任务详情' : '结论详情') }}</h4><ProjectItemFields v-model="draft.fields" :kind="itemKind(draft.action)" />
            </template>
          </template>
        </template>
        <label v-if="row.needs_resync" class="check"><input v-model="reviewed" type="checkbox" :value="row.minutes_item_id" />我已核对这条归属</label>
      </article>
      <button v-if="data.allocations.length" class="primary" :disabled="!ready || conflict || !confirmable.length" @click="confirm()">确认归属</button>
    </fieldset>
    <p v-if="busy && !suggesting" class="meta" role="status">正在处理事项归属…</p>
  </section>
</template>
