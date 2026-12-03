<script setup lang="ts">
import { computed } from 'vue'
import type { ProjectRef } from '../types/stage2'
import { sourceLocation } from '../utils/project'
const props = defineProps<{ refs: ProjectRef[]; meetingId?: number | null }>()
const links = computed(() => props.refs.map(ref => ({ ref, to: sourceLocation(ref, props.meetingId) })))
</script>
<template>
  <div v-if="links.length" class="source-chips">
    <template v-for="({ ref: source, to }, i) in links" :key="i">
      <RouterLink v-if="to" class="button source-chip" :title="source.quote" :to="to">会议 {{ source.meeting_id ?? meetingId }} · 原文第 {{ source.segment_index + 1 }} 段</RouterLink>
      <span v-else class="meta">原文第 {{ source.segment_index + 1 }} 段 · {{ source.quote }}</span>
    </template>
  </div>
</template>
