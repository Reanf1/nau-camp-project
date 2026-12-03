<script setup lang="ts">
import { requestNumber } from '../utils/requestId'
import { onMounted, ref } from 'vue'
import { errorText } from '../api/client'
import { confirmAllocations, getAllocations, listProjects, suggestAllocations } from '../api/stage2'
import type { AllocationOut, AllocationsOut, ProjectOut } from '../types/stage2'
import { allocationChoice, buildAllocations, type AllocationChoice } from '../utils/projectReview'
import { suggestedGroup } from '../utils/project'
import ProjectEditDialog from './ProjectEditDialog.vue'

const props = defineProps<{ meetingId: number }>()
const emit = defineEmits<{ confirmed: [projects: ProjectOut[]] }>()
const projects = ref<ProjectOut[]>([]), data = ref<AllocationsOut>(), choices = ref<Record<number, AllocationChoice>>({})
const creating = ref<{ ids: number[]; name?: string }>()
const error = ref(''), busy = ref(false), message = ref('')
const requestId = requestNumber()
function accept(value: AllocationsOut) {
  data.value = value
  choices.value = Object.fromEntries(value.allocations.map(row => [row.minutes_item_id, allocationChoice(row)]))
  const assigned = new Set(value.allocations.filter(r => r.status === 'confirmed').map(r => r.project_id))
  emit('confirmed', projects.value.filter(p => assigned.has(p.id)))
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
function changeDecision(row: AllocationOut, event: Event) {
  const select = event.target as HTMLSelectElement
  const choice = choices.value[row.minutes_item_id]
  if (select.value === 'assign_new') {
    // 取消弹窗可回到原来的决定，项目创建成功后才更新下拉框。
    select.value = choice.decision
    creating.value = { ids: [row.minutes_item_id] }
  } else choice.decision = select.value === 'assign_existing' ? 'assign_existing' : 'unassign'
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
    accept(result); message.value = '事项归属已确认，可按项目比对变更。'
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
        <div class="form-grid">
          <label>归属决定<select :value="choices[row.minutes_item_id].decision" @change="changeDecision(row, $event)">
          <option value="assign_existing">归入已有项目</option><option value="assign_new">新建项目</option><option value="unassign">暂不归属</option></select></label>
          <label v-if="choices[row.minutes_item_id].decision === 'assign_existing'">目标项目<select v-model="choices[row.minutes_item_id].projectId">
            <option :value="undefined" disabled>请选择项目</option><option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</option></select></label>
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
