<script setup lang="ts">
import { goBack } from '../utils/navigation'
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getTopic, listDecisions, listMaterials } from '../api/stage3'
import type { DecisionAnswerOut, DecisionRef, MaterialOut, Snapshot, TopicOut } from '../types/stage3'
import { topicError } from '../utils/topic'
import { localMinute } from '../utils/meetingForm'
import { minutesSyncKey } from '../utils/minutesSync'
import TopicMaterials from '../components/TopicMaterials.vue'
import DecisionQuestion from '../components/DecisionQuestion.vue'
import RealtimeVoice from '../components/RealtimeVoice.vue'
import DecisionAnswer from '../components/DecisionAnswer.vue'
import SourceRevisionDrawer from '../components/SourceRevisionDrawer.vue'
import AppSelect from '../components/AppSelect.vue'
const router = useRouter(), id = Number(useRoute().params.id),
  topic = ref<TopicOut>(),
  materials = ref<MaterialOut[]>([]),
  answers = ref<DecisionAnswerOut[]>([])
const mode = ref<'question' | 'voice'>('question'), voice = ref<InstanceType<typeof RealtimeVoice>>()
const questionPanel = ref<InstanceType<typeof DecisionQuestion>>()
const resultPanel = ref<HTMLElement>()
const selected = ref<number>(),
  active = computed(() => answers.value.find((a) => a.id === selected.value))
const source = ref<{
  materialId: number
  revisionId: number
  version: number
  title: string
  citation?: DecisionRef
}>()
const loading = ref(true),
  error = ref('')
const materialsStale = ref(false)
let readingMaterials: Promise<void> | undefined
function refreshMaterials() {
  if (readingMaterials) return readingMaterials
  const previous = materials.value
  readingMaterials = listMaterials(id).then(list => {
    // 读取期间可能刚保存或归档了材料，保留较新的本地结果。
    if (materials.value === previous) materials.value = list
    materialsStale.value = false
  }).finally(() => {
    readingMaterials = undefined
  })
  return readingMaterials
}
async function refresh() {
  const [latestTopic] = await Promise.all([getTopic(id), refreshMaterials()])
  topic.value = latestTopic
}
async function load() {
  loading.value = true
  error.value = ''
  try {
    const [, history] = await Promise.all([refresh(), listDecisions(id)])
    answers.value = history
    selected.value = history[0]?.id
  } catch (e) {
    error.value = topicError(e)
  } finally {
    loading.value = false
  }
}
let mounted = false
async function refreshQuietly() {
  try {
    await refreshMaterials()
  } catch {
    if (mounted) materialsStale.value = true
  }
}
function refreshWhenVisible() {
  if (document.visibilityState === 'visible') void refreshQuietly()
}
async function storageChanged(event: StorageEvent) {
  if (event.key !== minutesSyncKey) return
  // 变更通知可能晚于已发出的读取请求，此时应再取一次最新版本。
  if (readingMaterials) await readingMaterials.catch(() => {})
  if (mounted) refreshQuietly()
}
onMounted(() => {
  mounted = true
  window.addEventListener('focus', refreshQuietly)
  window.addEventListener('pageshow', refreshQuietly)
  window.addEventListener('storage', storageChanged)
  document.addEventListener('visibilitychange', refreshWhenVisible)
  void load()
})
onBeforeUnmount(() => {
  mounted = false
  window.removeEventListener('focus', refreshQuietly)
  window.removeEventListener('pageshow', refreshQuietly)
  window.removeEventListener('storage', storageChanged)
  document.removeEventListener('visibilitychange', refreshWhenVisible)
})
function update(m: MaterialOut) {
  materials.value = [...materials.value.filter((r) => r.id !== m.id), ...(m.archived_at ? [] : [m])].sort(
    (a, b) => a.id - b.id
  )
}
function showAnswer(a: DecisionAnswerOut) {
  if (a.topic_id !== id) return
  answers.value = [a, ...answers.value.filter((old) => old.id !== a.id)].sort((x, y) => y.id - x.id)
  selected.value = a.id
  void nextTick(() => resultPanel.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
}
// 引文始终打开分析时的材料版本，列表中的「查看原文」打开当前版本。
function view(s: Snapshot, r: DecisionRef) {
  source.value = {
    materialId: s.material_id,
    revisionId: s.material_revision_id,
    version: s.version,
    title: s.title,
    citation: r
  }
}
function read(m: MaterialOut) {
  source.value = {
    materialId: m.id,
    revisionId: m.material_revision_id,
    version: m.current_version,
    title: m.title
  }
}
</script>
<template>
  <button class="back-link" type="button" @click="goBack(router, '/topics')">← 返回</button>
  <p v-if="error" class="notice error" role="alert">{{ error }} <button @click="load">重新读取主题</button></p>
  <p v-if="loading" class="paper empty" role="status">正在读取决策工作台…</p>
  <template v-else-if="topic && !error">
    <header class="work-heading">
      <div>
        <h1>{{ topic.title }}</h1>
        <p v-if="topic.description" class="read-content">{{ topic.description }}</p>
      </div>
    </header>
    <div class="topic-grid">
      <div>
        <p v-if="materialsStale" class="notice amber" role="status">暂时无法刷新材料，当前显示上次读取的内容。 <button @click="refreshQuietly">重试</button></p>
        <TopicMaterials :topic-id="id" :materials="materials" :refresh="refresh" @update="update" @view="read" />
      </div>
      <div class="panel-stack">
        <section class="paper editor-section topic-flow">
          <h2>向材料提问</h2>
          <div class="work-tabs question-tabs" aria-label="提问方式">
            <button :aria-pressed="mode === 'question'" @click="mode = 'question'">文字 / 音频提问</button>
            <button :aria-pressed="mode === 'voice'" @click="mode = 'voice'">实时语音对话</button>
            <template v-if="voice?.connected && mode === 'question'">
              <span class="tag" role="status">{{ voice.status }}</span>
              <button type="button" @click="voice.disconnect()">结束语音</button>
            </template>
            <span v-if="mode === 'voice' && questionPanel?.recording" class="tag" role="status">提问录音中</span>
          </div>
          <DecisionQuestion v-show="mode === 'question'" ref="questionPanel" :topic-id="id" :count="materials.length" :refresh="refresh" @answer="showAnswer" />
          <RealtimeVoice v-show="mode === 'voice'" ref="voice" :topic-id="id" :count="materials.length" @answer="showAnswer" />
        </section>
        <section ref="resultPanel" class="paper editor-section topic-flow analysis-records">
          <h2>
            分析记录 <span class="count">{{ answers.length }}</span>
          </h2>
          <label v-if="answers.length"
            >查看分析<AppSelect
              v-model="selected"
              label="查看分析"
              :options="
                answers.map((a) => ({ value: a.id, label: localMinute(a.created_at) + ' · ' + a.question_text }))
              "
          /></label>
          <p v-else class="meta">暂无已发布的分析。</p>
          <DecisionAnswer v-if="active" :key="active.id" :answer="active" @view="view" />
        </section>
      </div>
    </div>
    <SourceRevisionDrawer
      :source="source"
      :archived="!!source && !materials.some((m) => m.id === source?.materialId)"
      @close="source = undefined"
    />
  </template>
</template>
<style>
.topic-grid {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
  margin-top: 1.2rem;
  gap: 1.2rem;
  align-items: start;
}
.topic-grid > *,
.topic-grid .panel-stack > * {
  min-width: 0;
  overflow-wrap: anywhere;
}
.topic-flow > * + * {
  margin-block-start: .75rem;
}
.voice-actions {
  margin-top: .85rem;
}
.voice-body, .voice-actions + .meta { margin-top: .75rem; }
/* 隐藏静音设置时保留其列宽，窄屏下两种布局均占整行。 */
.form-grid.voice-settings {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.voice-message {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: .32rem .5rem;
  margin-top: .85rem;
}
.voice-message label { grid-column: 1 / -1; }
.voice-message button { white-space: nowrap; }
.topic-scroll {
  max-height: min(68vh, 42rem);
  overflow: auto;
  overscroll-behavior: contain;
}
.topic-scroll:has(> .entry) { padding: 0 .25rem .45rem; }
.voice-captions {
  max-height: 12rem;
  margin-top: 0.8rem;
}
.analysis-records { scroll-margin-top: 1rem; }
.question-tabs { align-items: center; }
.analysis-records > .decision-result, .decision-result > section {
  border-top: 1px solid var(--line);
  padding-top: 1rem;
  margin-top: 1rem;
}
.decision-result .entry p, .evidence-text { line-height: 1.7; }
.decision-result .entry > :is(.tag, h4) + p, .conflict-sides strong + p { margin-top: .5rem; }
.decision-result section > h3 + p { margin-top: .6rem; }
.conflict-sides {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.8rem;
  margin-top: .75rem;
}
.conflict-sides > div {
  min-width: 0;
  background: #f3f6ef;
  border: 1px solid #d2ddd0;
  border-radius: 4px;
  padding: .85rem;
}
.evidence-link {
  display: inline-block;
  max-width: 100%;
  color: #184e38;
  border-color: #769382;
  background: #eff6ed;
  white-space: normal;
  overflow-wrap: anywhere;
  text-align: left;
}
.evidence-text {
  margin-top: .85rem;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.evidence-text mark {
  background: #ffe194;
  color: #302910;
}
@media (max-width: 880px) {
  .topic-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 640px) {
  .form-grid.voice-settings { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 540px) {
  .conflict-sides {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
