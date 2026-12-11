<script setup lang="ts">
import { computed } from 'vue'
import { ElDropdown, ElDropdownMenu, ElDropdownItem } from 'element-plus'
import 'element-plus/es/components/dropdown/style/css'
import type { Document, ExportFormat, Meeting, Minutes, RegenerateScope } from '../types/stage1'
import { localMinute, meetingModelLabel, meetingTime } from '../utils/meetingForm'
import { regenerateOptions } from '../utils/workbench'

const props = defineProps<{
  meeting: Meeting
  minutes: Minutes | null
  latest?: Document
  showMinutesActions: boolean
  operation: string
  saved: boolean
  exporting: boolean
  exportDisabled: boolean
}>()
const emit = defineEmits<{
  edit: []
  audio: []
  history: []
  regenerate: [scope: RegenerateScope]
  export: [format: ExportFormat]
}>()
const busy = computed(() => !!props.operation)
const lastModified = computed(() => {
  const times = [props.meeting.updated_at, props.minutes?.updated_at, props.latest?.created_at]
  const newest = times.filter((time): time is string => !!time).sort((a, b) => Date.parse(b) - Date.parse(a))[0]
  return newest ? localMinute(newest) : '未记录'
})
const formats: { id: ExportFormat; label: string }[] = [
  { id: 'docx', label: 'Word (.docx)' }, { id: 'xlsx', label: 'Excel (.xlsx)' }, { id: 'md', label: 'Markdown (.md)' },
]
</script>

<template>
  <div class="work-heading">
    <div>
      <h1>{{ meeting.title || '未命名会议' }}</h1>
      <p class="meta work-meta">
        <span>会议时间 · {{ meetingTime(meeting) }}</span>
        <span>参会人 · {{ meeting.participants.join('、') || '未提及' }}</span>
        <span>模型 · {{ meetingModelLabel(minutes?.model_name || meeting.model_name) || '尚无记录' }}</span>
        <span>最后修改时间 · {{ lastModified }}</span>
      </p>
    </div>
    <div class="toolbar-actions">
      <button v-if="meeting.latest_speech_job_status != null" :disabled="busy" @click="emit('audio')">查看/重校原录音</button>
      <template v-if="showMinutesActions">
        <button :disabled="busy" @click="emit('edit')">编辑主题</button>
        <el-dropdown v-if="saved" trigger="click" :disabled="busy" @command="emit('regenerate', $event)">
          <button :disabled="busy">{{ operation === 'generate' ? '重新生成中…' : '重新生成 ▾' }}</button>
          <template #dropdown><el-dropdown-menu>
            <el-dropdown-item v-for="(option, scope) in regenerateOptions" :key="scope" :command="scope">{{ option.label }}</el-dropdown-item>
          </el-dropdown-menu></template>
        </el-dropdown>
        <el-dropdown trigger="click" :disabled="exportDisabled" @command="emit('export', $event)">
          <button :disabled="exportDisabled">{{ exporting ? '导出中…' : '导出 ▾' }}</button>
          <template #dropdown><el-dropdown-menu>
            <el-dropdown-item v-for="format in formats" :key="format.id" :command="format.id">{{ format.label }}</el-dropdown-item>
          </el-dropdown-menu></template>
        </el-dropdown>
        <button @click="emit('history')">历史修改记录</button>
      </template>
    </div>
  </div>
</template>
