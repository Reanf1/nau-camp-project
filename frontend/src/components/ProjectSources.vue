<script setup lang="ts">
import { computed, inject, onBeforeUnmount, useId } from 'vue'
import type { ProjectRef } from '../types/stage2'
import { projectSourcePane, sourceLocation } from '../utils/project'
const props = defineProps<{ refs: ProjectRef[]; meetingId?: number | null; inline?: boolean; itemId?: number | null }>()
const sidebar = inject(projectSourcePane, null), id = useId()
const links = computed(() => props.refs.map((source, index) => {
  const meetingId = source.meeting_id ?? props.meetingId
  return { source: { ...source, meeting_id: meetingId }, to: sourceLocation(source, props.meetingId, props.itemId), button: [id, index, source.document_id, source.segment_index, source.char_start, source.char_end].join(':'),
    local: sidebar && (props.inline || meetingId === sidebar.meetingId) }
}))
onBeforeUnmount(() => {
  if (sidebar && links.value.some(link => link.button === sidebar.active.value)) sidebar.clear()
})
</script>
<template>
  <div v-if="links.length" class="source-chips">
    <template v-for="link in links" :key="link.button">
      <button v-if="link.local && sidebar" :id="link.button" type="button" class="source-chip" :title="link.source.quote" :aria-pressed="sidebar.active.value === link.button"
        @click="sidebar.show(link.button, link.source)">查看出处 · 原文第 {{ link.source.segment_index + 1 }} 段</button>
      <RouterLink v-else-if="link.to" class="button source-chip" :title="link.source.quote" :to="link.to">查看出处 · 原文第 {{ link.source.segment_index + 1 }} 段</RouterLink>
      <span v-else class="meta">原文第 {{ link.source.segment_index + 1 }} 段 · {{ link.source.quote }}</span>
    </template>
  </div>
</template>
