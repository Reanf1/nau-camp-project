<script setup lang="ts">
import type { EventOut } from '../types/stage2'
import { localMinute, meetingTime } from '../utils/meetingForm'
import { meetingLinkLocation } from '../utils/project'
import ProjectFieldDiff from './ProjectFieldDiff.vue'
import ProjectSources from './ProjectSources.vue'

defineProps<{ events: EventOut[] }>()
function eventStyle(event: EventOut) {
  if (!event.active || /^(delete|remove|withdraw)_/.test(event.action)) return 'event-withdrawn'
  return /^(create|add)_/.test(event.action) ? 'event-created' : 'event-updated'
}
const actions: Record<EventOut['action'], string> = { create_task: '新增任务', update_task: '修改任务', delete_task: '删除任务',
  create_conclusion: '新增结论', update_conclusion: '修改结论', delete_conclusion: '删除结论',
  keep_stale_item: '确认保留旧条目', withdraw_stale_item: '撤回过时条目',
  add_meeting: '新增关联会议', remove_meeting: '移除关联会议', delete_meeting: '删除关联会议' }
</script>
<template>
  <div v-if="events.length" class="project-event-list">
    <article v-for="event in events" :key="event.id" class="project-event" :class="eventStyle(event)">
      <div class="section-head"><strong>{{ actions[event.action] }} · {{ [event.target_code, event.target_title].filter(Boolean).join(' · ') }}</strong>
        <span v-if="!event.active" class="tag amber">已撤回</span>
        <span v-if="event.target_type === 'task' && event.source_item_type === 'conclusion'" class="tag">由结论推进</span></div>
      <p class="meta work-meta"><time>修改时间 · {{ localMinute(event.created_at) }}</time>
        <span v-if="event.source_kind === 'manual'">项目内修改</span>
        <span v-else-if="event.source_kind === 'system'">随会议删除自动撤回</span>
        <span v-if="event.meeting_deleted">{{ meetingTime({ meeting_datetime: event.meeting_datetime ?? undefined }) }} 来源会议已删除（{{ event.meeting_title || '原名未记录' }}）</span>
        <RouterLink v-else-if="event.meeting_id" class="text-link" :to="meetingLinkLocation(event.meeting_id, event.source_refs[0], event.source_minutes_item_id)">相关会议 · {{ meetingTime({ meeting_datetime: event.meeting_datetime ?? undefined }) }} {{ event.meeting_title || '查看会议' }}</RouterLink></p>
      <ProjectFieldDiff v-if="event.target_type !== 'meeting' && !event.affected_items.length" :before="event.action === 'keep_stale_item' ? null : event.before_snapshot" :after="event.after_snapshot" />
      <ProjectSources :item-id="event.source_minutes_item_id" :refs="event.source_refs" :meeting-id="event.meeting_id" />
      <ul v-if="event.affected_items.length" class="affected-items" aria-label="随会议撤回的条目"><li v-for="item in event.affected_items" :key="item.entity_type + item.id">
        {{ item.entity_type === 'task' ? '任务' : '结论' }} {{ item.code }} · {{ item.title }} <span class="tag">{{ item.disposition === 'deleted' ? '已删除' : '已恢复' }}</span>
        <ProjectFieldDiff :before="item.before_snapshot" :after="item.after_snapshot" /></li></ul>
    </article>
  </div>
  <p v-else class="meta">暂无变化记录。</p>
</template>
