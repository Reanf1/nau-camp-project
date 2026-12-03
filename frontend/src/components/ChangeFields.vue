<script setup lang="ts">
import { computed } from 'vue'
import { factStatuses, factTypes, metricLabel, metrics, presences, taskStatuses, type Payload } from '../utils/project'

const props = defineProps<{ kind: 'task' | 'fact'; base: Record<string, unknown>; fixedMetric?: boolean }>()
const patch = defineModel<Payload>({ required: true })
const data = computed(() => ({ ...props.base, ...patch.value }))
// 编辑已有记录只发实际改动的字段，避免把打开表单时的旧值一并写回。
function input(key: string, event: Event) {
  const value = (event.target as HTMLInputElement).value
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
    <label>状态<select :value="data.status ?? ''" @change="input('status', $event)"><option disabled value="">请选择</option>
      <option v-for="(name, key) in kind === 'task' ? taskStatuses : factStatuses" :key="key" :value="key">{{ name }}</option></select></label>
    <template v-if="kind === 'task'">
      <label>负责人<input :value="data.owner" @input="input('owner', $event)" /></label>
      <label>负责人确认情况<select :value="data.owner_status ?? ''" @change="input('owner_status', $event)"><option disabled value="">请选择</option>
        <option v-for="(name, key) in presences" :key="key" :value="key">{{ name }}</option></select></label>
      <label>截止日期<input type="date" :value="data.due_date" @input="input('due_date', $event)" /></label>
      <label>期限确认情况<select :value="data.due_date_status ?? ''" @change="input('due_date_status', $event)"><option disabled value="">请选择</option>
        <option v-for="(name, key) in presences" :key="key" :value="key">{{ name }}</option></select></label>
      <label>截止时间（展示）<input :value="data.due_time_display" @input="input('due_time_display', $event)" /></label>
      <label>任务说明<textarea :value="String(data.description ?? '')" rows="2" @input="input('description', $event)" /></label>
      <label>最新进展<textarea :value="String(data.progress_note ?? '')" rows="2" @input="input('progress_note', $event)" /></label>
    </template>
    <template v-else>
      <label>事实类型<select :value="data.fact_type ?? ''" @change="input('fact_type', $event)"><option disabled value="">请选择</option>
        <option v-for="(name, key) in factTypes" :key="key" :value="key">{{ name }}</option></select></label>
      <label v-if="data.fact_type === 'metric'">统计口径<select :disabled="fixedMetric" :value="data.metric_key ?? ''" @change="input('metric_key', $event)">
        <option value="">以事实标题作为口径</option><option v-for="(name, key) in metrics" :key="key" :value="key" :title="key">{{ name }}</option>
        <option v-if="data.metric_key && !Object.hasOwn(metrics, String(data.metric_key))" :value="data.metric_key" :title="String(data.metric_key)">{{ metricLabel(data.metric_key, data.title) }}</option></select></label>
      <label>当前值<textarea :value="String(data.current_value ?? '')" rows="2" @input="input('current_value', $event)" /></label>
      <label>冲突说明<textarea :value="String(data.conflict_notes ?? '')" rows="2" @input="input('conflict_notes', $event)" /></label>
    </template>
  </div>
</template>
