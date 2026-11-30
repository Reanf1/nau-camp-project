<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { getAuditLogs } from '../api/stage1'
import { errorText } from '../api/client'
import type { Audit } from '../types/stage1'
import AppDialog from './AppDialog.vue'

const props = defineProps<{ meetingId: number }>()
defineEmits<{ close: [] }>()
const logs = ref<Audit[]>([]), loading = ref(true), error = ref('')
const names = { update_meeting: '编辑会议', delete: '删除会议', replace_document: '替换原文', regenerate_overwrite: '覆盖重生成', edit: '编辑纪要' }
async function load() {
  loading.value = true; error.value = ''
  try { logs.value = await getAuditLogs(props.meetingId) }
  catch (cause) { error.value = errorText(cause) }
  finally { loading.value = false }
}
onMounted(load)
</script>

<template>
  <AppDialog title="修改记录" drawer @cancel="$emit('close')">
    <p v-if="loading" role="status">正在读取记录…</p>
    <p v-else-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重试</button></p>
    <p v-else-if="!logs.length" class="meta">暂无修改记录</p>
    <article v-for="log in logs" :key="log.id" class="audit-entry">
      <h3>{{ names[log.action] }}</h3><time class="meta">{{ new Date(log.created_at).toLocaleString('zh-CN') }}</time>
      <details><summary>查看变更详情</summary>
        <template v-if="log.before_json"><h4>修改前</h4><pre>{{ JSON.stringify(log.before_json, null, 2) }}</pre></template>
        <template v-if="log.after_json"><h4>修改后</h4><pre>{{ JSON.stringify(log.after_json, null, 2) }}</pre></template>
        <p class="meta">排查编号 {{ log.trace_id }}</p>
      </details>
    </article>
  </AppDialog>
</template>
