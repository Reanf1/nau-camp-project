<script setup lang="ts">
import AppSelect from './AppSelect.vue'
import { requestNumber } from '../utils/requestId'
import { computed, ref, watch } from 'vue'
import { ApiError, errorText } from '../api/client'
import { manualChange } from '../api/stage2'
import type { FactOut, Manual, ProjectOut, TaskOut } from '../types/stage2'
import { type Payload } from '../utils/project'
import ChangeFields from './ChangeFields.vue'
import AppDialog from './AppDialog.vue'
const props = defineProps<{ project: ProjectOut; tasks: TaskOut[]; facts: FactOut[]; initialKind?: 'task' | 'fact'; initialId?: number }>()
const emit = defineEmits<{ close: []; saved: []; refresh: [] }>()
const kind = ref<'task' | 'fact'>(props.initialKind ?? 'task'), target = ref(props.initialId)
const patch = ref<Payload>({}), reason = ref(''), error = ref(''), busy = ref(false), stale = ref(false)
const requestId = requestNumber()
const options = computed(() => kind.value === 'task' ? props.tasks : props.facts)
const base = computed<Record<string, unknown>>(() => {
  const record = options.value.find(r => r.id === target.value)
  return record ? { ...record } : {}
})
watch(target, () => { patch.value = {}; error.value = '' })
function changeKind() { target.value = undefined; patch.value = {} }
async function save() {
  if (busy.value) return
  busy.value = true; error.value = ''; stale.value = false
  try {
    const payload = { ...patch.value }
    const values = { ...base.value, ...payload } as Payload
    if (!target.value && !values.title?.trim()) throw new Error('请填写标题')
    if (kind.value === 'fact' && !target.value && (!values.fact_type || !values.current_value?.trim())) throw new Error('请填写事实类型和当前值')
    if (values.fact_type === 'metric' && !values.metric_key) payload.metric_key = values.title?.trim()
    if ('due_date' in payload && !payload.due_date) payload.due_date = null
    if (!Object.keys(payload).length) throw new Error('请先填写要新增或更正的字段')
    const body: Omit<Manual, 'request_id'> = { expected_state_revision: props.project.state_revision, entity_type: kind.value,
      target_id: target.value, payload, change_reason: reason.value.trim() }
    await manualChange(props.project.id, { ...body, request_id: requestId(body) })
    emit('saved')
  } catch (cause) { error.value = errorText(cause); stale.value = cause instanceof ApiError && cause.code === 40903 }
  finally { busy.value = false }
}
</script>
<template>
  <AppDialog title="人工补录 / 更正" @cancel="!busy && emit('close')">
    <fieldset :disabled="busy"><div class="form-grid">
      <label>记录类型<AppSelect v-model="kind" label="记录类型" :options="[{ value: 'task', label: '任务' }, { value: 'fact', label: '事实、数字或风险' }] as const" @change="changeKind" /></label>
      <label>操作对象<AppSelect v-model="target" label="操作对象"
        :options="[{ value: undefined, label: '新增记录' }, ...options.map(r => ({ value: r.id, label: ('task_code' in r ? r.task_code : r.fact_code) + ' · ' + r.title }))]" /></label></div>
      <ChangeFields v-model="patch" :kind="kind" :base="base" :fixed-metric="!!base.metric_key" />
      <label>变更原因<textarea v-model="reason" rows="2" required placeholder="说明本次补录或更正的依据" /></label></fieldset>
    <p v-if="error" class="notice error" role="alert">{{ error }} <button v-if="stale" @click="emit('refresh')">读取最新版本</button></p>
    <template #actions><button :disabled="busy" @click="emit('close')">取消</button>
      <button class="primary" :disabled="busy || !reason.trim()" @click="save">保存变更</button></template>
  </AppDialog>
</template>
