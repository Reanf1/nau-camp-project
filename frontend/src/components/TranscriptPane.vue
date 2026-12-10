<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { getDocument } from '../api/stage1'
import { errorText } from '../api/client'
import type { Document, Ref as Source } from '../types/stage1'
import { localMinute } from '../utils/meetingForm'
import { codepoints, highlightSegment, segmentRef } from '../utils/codepoint'

const props = defineProps<{ latest: Document; cited?: Document; boundId: number | null; picking: boolean; busy: boolean; readonly?: boolean }>()
const emit = defineEmits<{ edit: []; pick: [source: Source]; cancel: []; changeVersion: [] }>()
const shown = ref(props.latest), selected = ref<Source | null>(null), error = ref(''), loading = ref(false)
const list = ref<HTMLElement>(), panel = ref<HTMLElement>()
const cache = new Map<number, Document>()
if (props.cited) cache.set(props.cited.id, props.cited)
const isHistory = computed(() => shown.value.id !== props.latest.id && shown.value.id !== props.boundId)
let sequence = 0
const points = computed(() => codepoints(shown.value.normalized_text))
const segments = computed(() => shown.value.segments.map(segment => ({
  segment, ...highlightSegment(points.value, segment, selected.value),
})))

watch(() => props.latest, latest => {
  emit('changeVersion')
  ++sequence
  cache.set(shown.value.id, shown.value)
  cache.set(latest.id, latest)
  shown.value = latest; selected.value = null; error.value = ''; loading.value = false
}, { immediate: true })
onBeforeUnmount(() => { ++sequence })

async function display(id: number, source: Source | null = null, sourceMeetingId?: number, centerExcerpt = false) {
  const turn = ++sequence
  loading.value = true; error.value = ''
  try {
    const meetingId = sourceMeetingId ?? props.latest.meeting_id
    const cached = cache.get(id)
    const doc = cached?.meeting_id === meetingId ? cached : await getDocument(meetingId, id)
    if (turn !== sequence) return false
    cache.set(id, doc)
    shown.value = doc; selected.value = source; loading.value = false
    await nextTick()
    if (turn !== sequence) return false
    if (source) {
      const line = list.value?.querySelector('[data-index="' + source.segment_index + '"]')
      const excerpt = line?.querySelector('mark') ?? line
      if (centerExcerpt) {
        if (!excerpt) return false
        excerpt.scrollIntoView({ behavior: 'smooth', block: 'center' })
      } else if (sourceMeetingId && list.value && excerpt) {
        // 侧栏核对只移动原文容器，避免浏览器连同左侧编辑区一起滚动。
        const frame = list.value.getBoundingClientRect(), rect = excerpt.getBoundingClientRect()
        if (rect.top < frame.top || rect.height > list.value.clientHeight) list.value.scrollTop += rect.top - frame.top
        else if (rect.bottom > frame.bottom) list.value.scrollTop += rect.bottom - frame.bottom
      } else excerpt?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    } else if (list.value) list.value.scrollTop = 0
    return true
  } catch (cause) { if (turn === sequence) error.value = errorText(cause); return false }
  finally { if (turn === sequence) loading.value = false }
}
async function startPicking() {
  if (!props.boundId || !(await display(props.boundId))) return false
  panel.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  return true
}
function clearHighlight() {
  ++sequence
  selected.value = null; loading.value = false
}
function chooseVersion(id: number) {
  emit('changeVersion')
  void display(id)
}
// 窄屏先把标题和返回入口带入视口，段落已由 display 在原文内部定位。
function scrollToSource() {
  panel.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
defineExpose({ display, startPicking, clearHighlight, scrollToSource })
</script>

<template>
  <aside ref="panel" class="paper transcript-pane">
    <div class="section-head"><h2>会议原文</h2><slot name="navigation" /><button v-if="!readonly" :disabled="busy || picking" @click="emit('edit')">编辑原文</button></div>
    <div v-if="!readonly && ((boundId && boundId !== latest.id) || isHistory)" class="switcher version-switch">
      <button :disabled="picking" :aria-pressed="shown.id === latest.id" @click="chooseVersion(latest.id)">最新原文</button>
      <button v-if="boundId && boundId !== latest.id" :disabled="picking" :aria-pressed="shown.id === boundId" @click="chooseVersion(boundId)">原纪要对应原文</button>
      <button v-if="isHistory" aria-pressed="true" :disabled="picking">历史原文</button>
    </div>
    <p class="meta"><span v-if="shown.meeting_id !== latest.meeting_id">引用会议原文第 {{ shown.version }} 版 · </span><span v-else-if="shown.is_deleted || shown.id !== latest.id">历史原文第 {{ shown.version }} 版 · </span><span v-else-if="readonly">当前原文第 {{ shown.version }} 版 · </span>导入时间 · {{ localMinute(shown.created_at) }} · 段数 · {{ shown.segments.length }} · 字数 · {{ shown.char_count.toLocaleString() }}</p>
    <div v-if="picking" class="notice amber" role="status">点击一段原文以绑定出处。 <button class="quiet" @click="emit('cancel')">取消选择</button></div>
    <p v-if="error" role="alert" class="notice error">{{ error }}</p>
    <p v-if="loading" class="meta" role="status">正在读取原文版本…</p>
    <div ref="list" class="segment-list" :class="{ picking }">
      <div v-for="line in segments" :key="shown.id + '-' + line.segment.segment_index"
        class="segment" :class="{ highlighted: line.mark }" :data-index="line.segment.segment_index"
        :role="picking ? 'button' : undefined" :tabindex="picking ? 0 : undefined"
        @click="picking && !loading && !busy && emit('pick', segmentRef(shown, line.segment, points))"
        @keydown.enter.prevent="picking && !loading && !busy && emit('pick', segmentRef(shown, line.segment, points))"
        @keydown.space.self.prevent="picking && !loading && !busy && emit('pick', segmentRef(shown, line.segment, points))">
        <span class="sentence-no">{{ String(line.segment.segment_index + 1).padStart(2, '0') }}</span>
        <div><span v-if="line.speaker" class="speaker">{{ line.speaker }}</span>
          <p>{{ line.before }}<mark v-if="line.mark">{{ line.mark }}</mark>{{ line.after }}</p></div>
      </div>
    </div>
  </aside>
</template>
