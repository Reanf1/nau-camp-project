<script setup lang="ts">
import AppSelect from './AppSelect.vue'
import { statusOptions } from '../utils/project'
import type { ItemFields, ItemKind } from '../utils/projectFields'
defineProps<{ kind: ItemKind }>()
const fields = defineModel<ItemFields>({ required: true })
</script>
<template>
  <div class="item-fields">
    <template v-if="kind === 'task'">
      <label>任务名称<input v-model="fields.title" maxlength="255" required /></label>
      <div class="form-grid"><label>任务状态<AppSelect v-model="fields.status" label="任务状态" :options="statusOptions" /></label>
        <label>负责人<input v-model="fields.owner" maxlength="255" /></label>
        <label>截止时间<input v-model="fields.deadline" maxlength="128" placeholder="日期或会议约定的时间" /></label></div>
      <label>任务说明 <small>（选填）</small><textarea v-model="fields.description" rows="2" /></label>
      <label>进展说明 <small>（选填）</small><textarea v-model="fields.progress_note" rows="2" /></label>
    </template>
    <template v-else><label>结论内容<textarea v-model="fields.content" rows="2" required /></label>
      <label>补充说明 <small>（选填）</small><textarea v-model="fields.note" rows="2" /></label></template>
  </div>
</template>
