<script setup lang="ts">
import AppSelect from './AppSelect.vue'
import { labelOptions } from '../utils/selectOptions'
import { computed } from 'vue'
import { factStatuses, factTypes, metricLabel, metrics, presences, taskStatuses, type Payload } from '../utils/project'

const props = defineProps<{ kind: 'task' | 'fact'; base: Record<string, unknown>; fixedMetric?: boolean }>()
const patch = defineModel<Payload>({ required: true })
const data = computed(() => ({ ...props.base, ...patch.value }))
const placeholder = { value: '', label: '请选择', disabled: true }
const metricOptions = computed(() => {
  const options = [{ value: '', label: '以事实标题作为口径', title: '' }, ...labelOptions(metrics).map(o => ({ ...o, title: o.value }))]
  const key = String(data.value.metric_key ?? '')
  if (key && !Object.hasOwn(metrics, key)) options.push({ value: key, label: metricLabel(key, data.value.title), title: key })
  return options
})
// 编辑已有记录只发实际改动的字段，避免把打开表单时的旧值一并写回。
function input(key: string, event: Event) {
  update(key, (event.target as HTMLInputElement).value)
}
function update(key: string, value: string) {
  const changes: Record<string, string | null> = { [key]: key === 'due_date' && !value ? null : value }
  if (key === 'owner' || key === 'due_date') changes[key + '_status'] = value ? 'explicit' : 'unmentioned'
  const next: Record<string, unknown> = { ...patch.value }
  for (const [field, text] of Object.entries(changes)) {
    if (String(text ?? '') === String(props.base[field] ?? '')) delete next[field]
    else next[field] = text
  }
  patch.value = next
}
</script>
<template>
  <div class="form-grid">
    <label>标题<input :value="data.title" maxlength="255" @input="input('title', $event)" /></label>
    <label>状态<AppSelect label="状态" :model-value="String(data.status ?? '')" :options="[placeholder, ...labelOptions(kind === 'task' ? taskStatuses : factStatuses)]" @update:model-value="update('status', $event)" /></label>
    <template v-if="kind === 'task'">
      <label>负责人<input :value="data.owner" @input="input('owner', $event)" /></label>
      <label>负责人确认情况<AppSelect label="负责人确认情况" :model-value="String(data.owner_status ?? '')" :options="[placeholder, ...labelOptions(presences)]" @update:model-value="update('owner_status', $event)" /></label>
      <label>截止日期<input type="date" :value="data.due_date" @input="input('due_date', $event)" /></label>
      <label>期限确认情况<AppSelect label="期限确认情况" :model-value="String(data.due_date_status ?? '')" :options="[placeholder, ...labelOptions(presences)]" @update:model-value="update('due_date_status', $event)" /></label>
      <label>截止时间（展示）<input :value="data.due_time_display" @input="input('due_time_display', $event)" /></label>
      <label>任务说明<textarea :value="String(data.description ?? '')" rows="2" @input="input('description', $event)" /></label>
      <label>最新进展<textarea :value="String(data.progress_note ?? '')" rows="2" @input="input('progress_note', $event)" /></label>
    </template>
    <template v-else>
      <label>事实类型<AppSelect label="事实类型" :model-value="String(data.fact_type ?? '')" :options="[placeholder, ...labelOptions(factTypes)]" @update:model-value="update('fact_type', $event)" /></label>
      <label v-if="data.fact_type === 'metric'">统计口径<AppSelect label="统计口径" :disabled="fixedMetric" :model-value="String(data.metric_key ?? '')"
        :options="metricOptions" @update:model-value="update('metric_key', $event)" /></label>
      <label>当前值<textarea :value="String(data.current_value ?? '')" rows="2" @input="input('current_value', $event)" /></label>
      <label>冲突说明<textarea :value="String(data.conflict_notes ?? '')" rows="2" @input="input('conflict_notes', $event)" /></label>
    </template>
  </div>
</template>
