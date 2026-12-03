<script setup lang="ts">
import { actionFieldText, actionStatusLabel, type DraftItem } from '../utils/minutesDraft'

defineProps<{ item: Pick<DraftItem, 'owner' | 'owner_status' | 'due_time_display' | 'due_date_status' | 'status'> }>()
</script>

<template>
  <dl class="action-meta">
    <div><dt>负责人</dt><dd>{{ actionFieldText(item.owner, item.owner_status) }}</dd></div>
    <div><dt>截止时间</dt><dd>{{ actionFieldText(item.due_time_display, item.due_date_status) }}</dd></div>
    <div><dt>任务状态</dt><dd>{{ actionStatusLabel(item.status) }}</dd></div>
  </dl>
</template>
