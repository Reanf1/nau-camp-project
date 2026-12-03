<script setup lang="ts">
import AppSelect from './AppSelect.vue'
import { namedOptions } from '../utils/selectOptions'
import { requestNumber } from '../utils/requestId'
import { computed, onMounted, ref } from 'vue'
import { errorText } from '../api/client'
import { confirmAllocations, getAllocations, listProjects, suggestAllocations } from '../api/stage2'
import type { AllocationOut, AllocationsOut, ProjectOut } from '../types/stage2'
import { allocationChoice, buildAllocations, type AllocationChoice } from '../utils/projectReview'
import type { Item } from '../types/stage1'
import ActionItemMeta from './ActionItemMeta.vue'
import { suggestedGroup } from '../utils/project'
import ProjectEditDialog from './ProjectEditDialog.vue'

const props = defineProps<{ meetingId: number; actionItems: Item[] }>()
const actions = computed(() => new Map(props.actionItems.map(item => [item.id, item])))
const decisions = [{ value: 'assign_existing', label: '归入已有项目' }, { value: 'assign_new', label: '新建项目' },
  { value: 'unassign', label: '暂不归属' }] as const
const projects = ref<ProjectOut[]>([]), data = ref<AllocationsOut>(), choices = ref<Record<number, AllocationChoice>>({})
const creating = ref<{ ids: number[]; name?: string }>()
const error = ref(''), busy = ref(false), message = ref('')
const requestId = requestNumber()
function accept(value: AllocationsOut) {
  data.value = value
  choices.value = Object.fromEntries(value.allocations.map(row => [row.minutes_item_id, allocationChoice(row)]))
}
async function load(suggest = false) {
  busy.value = true; error.value = ''; message.value = ''
  try {
    const [list, value] = await Promise.all([listProjects(), suggest ? suggestAllocations(props.meetingId) : getAllocations(props.meetingId)])
    projects.value = list; accept(value)
    if (suggest) message.value = '归属建议已就绪，请逐项核对。'
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
onMounted(() => load())
function changeDecision(row: AllocationOut, decision: typeof decisions[number]['value']) {
  // 保存项目后才应用新归属，取消弹窗便会保留原决定。
  if (decision === 'assign_new') creating.value = { ids: [row.minutes_item_id] }
  else choices.value[row.minutes_item_id].decision = decision
}
function createSuggested(row: AllocationOut) {
  if (data.value && row.proposed_new_project_name) {
    creating.value = { ids: suggestedGroup(data.value.allocations, row), name: row.proposed_new_project_name }
  }
}
async function projectCreated(project: ProjectOut) {
  if (!creating.value) return
  projects.value = [project, ...projects.value]
  for (const id of creating.value.ids) choices.value[id] = { decision: 'assign_existing', projectId: project.id }
  creating.value = undefined
  busy.value = true; error.value = ''
  try { projects.value = await listProjects() }
  catch (cause) { error.value = '项目已创建，刷新列表失败。' + errorText(cause) }
  finally { busy.value = false }
}
async function confirm() {
  if (!data.value || busy.value) return
  busy.value = true; error.value = ''; message.value = ''
  try {
    const body = buildAllocations(data.value, choices.value)
    const result = await confirmAllocations(props.meetingId, { ...body, request_id: requestId(body) })
    projects.value = await listProjects()
    accept(result); message.value = '事项归属已确认，可前往「项目进度」查看。'
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
</script>
<template>
  <section class="paper editor-section">
    <div class="section-head"><h2>事项归属</h2><button :disabled="busy" @click="load(true)">AI 识别归属建议</button></div>
    <p v-if="error" class="notice error" role="alert">{{ error }} <button :disabled="busy" @click="load()">重新读取归属</button></p>
    <p v-if="message" class="notice success" role="status">{{ message }}</p>
    <fieldset :disabled="busy" v-if="data">
      <p v-if="!data.allocations.length" class="meta">当前纪要还没有可归属的正式结论或行动项。</p>
      <article v-for="row in data.allocations" :key="row.minutes_item_id" class="entry">
        <span class="tag">{{ row.item_type === 'action_item' ? '行动项' : '已确定结论' }}</span>
        <p class="read-content">{{ row.content }}</p>
        <ActionItemMeta v-if="row.item_type === 'action_item' && actions.has(row.minutes_item_id)" :item="actions.get(row.minutes_item_id)!" />
        <div class="form-grid allocation-fields">
          <label>归属决定<AppSelect label="归属决定" :model-value="choices[row.minutes_item_id].decision"
            :options="decisions" @update:model-value="changeDecision(row, $event)" /></label>
          <label v-if="choices[row.minutes_item_id].decision === 'assign_existing'">目标项目<AppSelect v-model="choices[row.minutes_item_id].projectId"
            label="目标项目" :options="[{ value: undefined, label: '请选择项目', disabled: true }, ...namedOptions(projects)]" /></label>
        </div>
        <div v-if="row.proposed_new_project_name && (choices[row.minutes_item_id].decision !== 'assign_existing' || !choices[row.minutes_item_id].projectId)" class="toolbar-actions">
          <span>AI 建议新建「{{ row.proposed_new_project_name }}」</span><button @click="createSuggested(row)">创建并归入</button>
        </div>
      </article>
      <button v-if="data.allocations.length" class="primary" @click="confirm">确认事项归属</button>
    </fieldset>
    <ProjectEditDialog v-if="creating" :projects="projects" :initial-name="creating.name" @saved="projectCreated" @close="creating = undefined" />
    <p v-if="busy" class="meta" role="status">正在处理事项归属…</p>
  </section>
</template>
