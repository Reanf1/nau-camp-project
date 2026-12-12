<script setup lang="ts">
import type { TaskPayload } from '../types/stage2'
import { taskLabel } from '../utils/project'
defineProps<{ task: TaskPayload }>()
</script>
<template>
  <dl class="action-meta"><div><dt>任务状态</dt><dd><span class="tag">{{ taskLabel(task.status) }}</span></dd></div>
    <div><dt>负责人</dt><dd>{{ task.owner || (task.owner_status === 'tbd' ? '待确认' : '未记录') }}</dd></div>
    <div><dt>截止时间</dt><dd>{{ task.due_time_display || task.due_date || task.due_date_raw || (task.due_date_status === 'tbd' ? '待确认' : '未记录') }}</dd></div></dl>
  <p v-if="task.description" class="read-content">任务说明：{{ task.description }}</p>
  <p v-if="task.progress_note" class="read-content">进展说明：{{ task.progress_note }}</p>
</template>
