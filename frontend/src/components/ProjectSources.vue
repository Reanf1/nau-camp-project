<script setup lang="ts">
import { computed } from 'vue'
import type { ProjectRef } from '../types/stage2'
import { sourceLocation } from '../utils/project'
const props = defineProps<{ refs: ProjectRef[]; meetingId?: number | null; preserveDraft?: boolean }>()
const links = computed(() => props.refs.map(ref => ({ ref, to: sourceLocation(ref, props.meetingId),
  // 跨会议会重建工作台，另开出处可保留当前会议尚未确认的表单。
  separate: !!(props.preserveDraft && ref.meeting_id && ref.meeting_id !== props.meetingId) })))
</script>
<template>
  <div v-if="links.length" class="source-chips">
    <template v-for="({ ref: source, to, separate }, i) in links" :key="i">
      <RouterLink v-if="to" class="button source-chip" :title="source.quote" :to="to" :target="separate ? '_blank' : undefined" :rel="separate ? 'noopener' : undefined">查看出处 · 原文第 {{ source.segment_index + 1 }} 段{{ separate ? '（新标签页）' : '' }}</RouterLink>
      <span v-else class="meta">原文第 {{ source.segment_index + 1 }} 段 · {{ source.quote }}</span>
    </template>
  </div>
</template>
