<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { getAuditLogs } from '../api/stage1'
import { errorText } from '../api/client'
import type { Audit } from '../types/stage1'
import { auditChanges } from '../utils/auditChanges'
import { localMinute } from '../utils/meetingForm'
import AppDialog from './AppDialog.vue'
import AuditChangeList from './AuditChangeList.vue'

const props = defineProps<{ meetingId: number }>()
defineEmits<{ close: [] }>()
const logs = ref<Audit[]>([]), loading = ref(true), error = ref('')
const names = { update_meeting: '编辑主题', delete: '删除会议', replace_document: '替换原文', regenerate_overwrite: '重新生成纪要', edit: '编辑纪要' }
const entries = computed(() => logs.value.map(log => ({ log, changes: auditChanges(log) })))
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
    <article v-for="{ log, changes } in entries" :key="log.id" class="audit-entry">
      <h3>{{ names[log.action] }}</h3><time class="meta">{{ localMinute(log.created_at) }}</time>
      <p v-if="!changes.length" class="meta">摘要和卡片内容与之前相同</p>
      <AuditChangeList v-else :groups="changes" />
    </article>
  </AppDialog>
</template>
