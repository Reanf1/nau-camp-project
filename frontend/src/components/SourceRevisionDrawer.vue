<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type { DecisionRef, RevisionOut } from '../types/stage3'
import { getRevision } from '../api/stage3'
import { evidenceSlice, topicError } from '../utils/topic'
import AppDialog from './AppDialog.vue'
const props = defineProps<{
  source?: { materialId: number; version: number; revisionId: number; title: string; citation?: DecisionRef }
  archived: boolean
}>()
defineEmits<{ close: [] }>()
const cache = new Map<string, RevisionOut>(),
  revision = ref<RevisionOut>(),
  error = ref(''),
  mark = ref<HTMLElement>()
const parts = ref<ReturnType<typeof evidenceSlice>>()
const title = computed(() => revision.value?.title ?? props.source?.title ?? '材料原文')
let turn = 0
async function load() {
  const n = ++turn,
    s = props.source
  revision.value = undefined
  parts.value = undefined
  error.value = ''
  if (!s) return
  const key = s.materialId + '/' + s.version
  try {
    const doc = cache.get(key) ?? (await getRevision(s.materialId, s.version))
    if (n !== turn) return
    if (doc.id !== s.revisionId || doc.material_id !== s.materialId || doc.version !== s.version)
      throw new Error('材料版本不匹配，请重新打开出处。')
    cache.set(key, doc)
    revision.value = doc
    parts.value = evidenceSlice(doc.normalized_text, s.citation)
    await nextTick()
    if (n === turn) mark.value?.scrollIntoView({ block: 'center' })
  } catch (e) {
    if (n === turn) error.value = topicError(e)
  }
}
watch(() => props.source, load, { immediate: true })
</script>
<template>
  <AppDialog v-if="source" drawer :title="title" @cancel="$emit('close')">
    <div class="draft-review">
      <p class="tag">
        {{
          archived || revision?.is_archived ? '已归档历史版本' : source.citation ? '分析时锁定版本' : '材料原文'
        }}（第 {{ source.version }} 版）
      </p>
      <p v-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重新读取</button></p>
      <p v-else-if="!parts" class="meta">正在读取原文…</p>
      <p v-else class="read-content evidence-text">
        <span v-text="parts.before" />
        <mark v-if="parts.mark" ref="mark" v-text="parts.mark" />
        <span v-text="parts.after" />
      </p>
    </div>
  </AppDialog>
</template>
