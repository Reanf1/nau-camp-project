<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { getAuditLogs } from '../api/stage1'
import { errorText } from '../api/client'
import type { Audit } from '../types/stage1'
import { historyEntries } from '../utils/auditChanges'
import { localMinute } from '../utils/meetingForm'
import AppDialog from './AppDialog.vue'
import AuditChangeList from './AuditChangeList.vue'

const props = defineProps<{ meetingId: number }>()
defineEmits<{ close: [] }>()
const logs = ref<Audit[]>([]), loading = ref(true), error = ref('')
const names: Record<Audit['action'], string> = {
  allocation_update: '确认项目归属', update_meeting: '编辑主题', delete: '删除会议', replace_document: '替换原文', edit: '编辑纪要',
  regenerate_summary: '重新生成摘要', regenerate_items: '重新生成事项', regenerate_overwrite: '重新生成全部',
}
const entries = computed(() => historyEntries(logs.value))
let sequence = 0
async function load() {
  const turn = ++sequence
  loading.value = true; error.value = ''
  try {
    const fresh = await getAuditLogs(props.meetingId)
    if (turn === sequence) logs.value = fresh
  } catch (cause) { if (turn === sequence) error.value = errorText(cause) }
  finally { if (turn === sequence) loading.value = false }
}
onMounted(load)
defineExpose({ load })
</script>

<template>
  <AppDialog title="历史修改记录" drawer @cancel="$emit('close')">
    <p v-if="loading" role="status">正在读取记录…</p>
    <p v-else-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重试</button></p>
    <p v-else-if="!logs.length" class="meta">暂无修改记录</p>
    <div v-else class="audit-history">
      <article v-for="{ log, changes, count } in entries" :key="log.id" class="audit-entry">
        <header class="audit-heading">
          <h3 class="tag">{{ names[log.action] }}</h3>
          <time class="meta" :datetime="log.created_at">{{ localMinute(log.created_at) }}</time>
          <span class="meta">{{ count }} 项变更</span>
        </header>
        <AuditChangeList v-if="count" :groups="changes" />
        <p v-else class="meta">{{ log.action === 'update_meeting' ? '会议信息与之前相同' : '摘要正文和卡片内容与之前相同' }}</p>
      </article>
    </div>
  </AppDialog>
</template>
