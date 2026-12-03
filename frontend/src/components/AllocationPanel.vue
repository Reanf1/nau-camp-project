<script setup lang="ts">
import { newRequestId, requestNumber } from '../utils/requestId'
import { computed, onMounted, ref } from 'vue'
import { errorText } from '../api/client'
import { confirmAllocations, getAllocations, listProjects, suggestAllocations } from '../api/stage2'
import type { AllocationsOut, ProjectOut } from '../types/stage2'
import { allocationChoice, buildAllocations, type AllocationChoice } from '../utils/projectReview'


const props = defineProps<{ meetingId: number }>()
const emit = defineEmits<{ confirmed: [projects: ProjectOut[]] }>()
const projects = ref<ProjectOut[]>([]), data = ref<AllocationsOut>(), choices = ref<Record<number, AllocationChoice>>({})
const names = ref<Record<string, string>>({}), error = ref(''), busy = ref(false), message = ref('')
const requestId = requestNumber()
function accept(value: AllocationsOut) {
  data.value = value
  choices.value = Object.fromEntries(value.allocations.map(row => [row.minutes_item_id, allocationChoice(row)]))
  names.value = Object.fromEntries(value.allocations.filter(r => r.draft_key && r.proposed_new_project_name).map(r => [r.draft_key!, r.proposed_new_project_name!]))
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
function newGroup(choice: AllocationChoice) {
  const key = newRequestId()
  names.value[key] = ''; choice.group = key
}
function chooseNew(choice: AllocationChoice) {
  if (choice.decision === 'assign_new' && !choice.group) newGroup(choice)
}
const usedGroups = computed(() => [...new Set(Object.values(choices.value).filter(c => c.decision === 'assign_new').map(c => c.group))])
async function confirm() {
  if (!data.value || busy.value) return
  busy.value = true; error.value = ''; message.value = ''
  try {
    const body = buildAllocations(data.value, choices.value, names.value)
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
        <div class="form-grid"><label>归属决定<select v-model="choices[row.minutes_item_id].decision" @change="chooseNew(choices[row.minutes_item_id])">
          <option value="assign_existing">归入已有项目</option><option value="assign_new">新建项目</option><option value="unassign">暂不归属</option></select></label>
          <label v-if="choices[row.minutes_item_id].decision === 'assign_existing'">目标项目<select v-model="choices[row.minutes_item_id].projectId">
            <option :value="undefined" disabled>请选择项目</option><option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</option></select></label>
          <label v-if="choices[row.minutes_item_id].decision === 'assign_new'">归入哪个新项目<select v-model="choices[row.minutes_item_id].group" @change="!choices[row.minutes_item_id].group && newGroup(choices[row.minutes_item_id])">
            <option v-for="(name, key, i) in names" :key="key" :value="key">{{ name || '待命名项目 ' + (i + 1) }}</option><option value="">另建一个新项目…</option>
          </select></label></div>
      </article>
      <div v-for="key in usedGroups" :key="key" class="entry"><label>新项目名称 <small>共 {{ Object.values(choices).filter(c => c.decision === 'assign_new' && c.group === key).length }} 条事项</small>
        <input v-model="names[key]" maxlength="255" placeholder="为这组事项命名" /></label>
        <p v-if="projects.some(p => p.name === names[key]?.trim()) || usedGroups.some(k => k !== key && names[k]?.trim() && names[k].trim() === names[key]?.trim())" class="notice amber">已有同名项目，请核对是否应归入同一个项目。</p></div>
      <button v-if="data.allocations.length" class="primary" @click="confirm">确认事项归属</button>
    </fieldset>
    <p v-if="busy" class="meta" role="status">正在处理事项归属…</p>
  </section>
</template>
