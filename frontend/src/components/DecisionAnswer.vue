<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref } from 'vue'
import type { DecisionAnswerOut, DecisionRef, Snapshot } from '../types/stage3'
import { readAnswer } from '../api/stage3'
import { localMinute } from '../utils/meetingForm'
import { capabilitiesKey, topicError } from '../utils/topic'
import DecisionSources from './DecisionSources.vue'
const props = defineProps<{ answer: DecisionAnswerOut }>()
const emit = defineEmits<{ view: [s: Snapshot, r: DecisionRef] }>()
function view(s: Snapshot, r: DecisionRef) {
  emit('view', s, r)
}
const caps = inject(capabilitiesKey),
  result = computed(() => props.answer.result_json),
  snapshot = computed(() => props.answer.material_snapshot_json)
const reading = ref<'idle' | 'loading' | 'playing' | 'paused'>('idle'),
  error = ref('')
let audio: HTMLAudioElement | undefined,
  url = '',
  turn = 0
function stop() {
  ++turn
  if (audio) {
    audio.onended = null
    audio.onerror = null
    audio.pause()
    audio.removeAttribute('src')
    audio.load()
    audio = undefined
  }
  if (url) {
    URL.revokeObjectURL(url)
    url = ''
  }
  reading.value = 'idle'
}
async function speak() {
  if (reading.value === 'playing') {
    audio?.pause()
    reading.value = 'paused'
    return
  }
  if (reading.value === 'loading') return
  const n = ++turn
  error.value = ''
  try {
    if (!audio) {
      reading.value = 'loading'
      const blob = await readAnswer({ decision_answer_id: props.answer.id })
      if (n !== turn) return
      url = URL.createObjectURL(blob)
      audio = new Audio(url)
      audio.onended = stop
      audio.onerror = () => {
        stop()
        error.value = '暂时无法播放朗读音频，请重试。'
      }
    }
    await audio.play()
    if (n === turn) reading.value = 'playing'
  } catch (e) {
    if (n === turn) {
      stop()
      error.value = topicError(e)
    }
  }
}
onBeforeUnmount(stop)
</script>
<template>
  <article class="paper editor-section decision-result topic-flow">
    <p class="meta">分析时间 · {{ localMinute(answer.created_at) }}</p>
    <h2>{{ answer.question_text }}</h2>
    <div class="badges">
      <span v-for="s in snapshot" :key="s.material_id" class="tag">{{ s.title }} · 第 {{ s.version }} 版</span>
    </div>
    <p v-if="answer.judgment_status === 'insufficient_evidence'" class="notice amber">
      依据不足 · 建议补充材料或人工复核
    </p>
    <div v-else class="badges"><span class="tag">依据充分</span></div>
    <div class="toolbar-actions">
      <button :disabled="!caps?.tts.available || reading === 'loading'" @click="speak">
        {{ { idle: '语音朗读', loading: '正在准备朗读…', playing: '暂停朗读', paused: '继续朗读' }[reading] }}
      </button>
      <button v-if="reading !== 'idle'" @click="stop">停止朗读</button
      ><small v-if="caps && !caps.tts.available">朗读服务暂不可用</small>
    </div>
    <p v-if="error" role="alert" class="notice error">{{ error }}</p>
    <details v-if="result.unverified_warnings.length" class="notice amber">
      <summary>出处核对说明（{{ result.unverified_warnings.length }}）</summary>
      <ul class="topic-scroll">
        <li v-for="(w, i) in result.unverified_warnings" :key="i">{{ w }}</li>
      </ul>
    </details>
    <section class="topic-flow">
      <h3>综合判断与建议下一步</h3>
      <span class="tag">推断</span>
      <p>{{ result.judgment.summary }}</p>
      <p v-if="result.judgment.stance" class="meta">{{ result.judgment.stance }}</p>
      <span class="tag">建议</span>
      <ul v-if="result.next_actions.length" class="topic-scroll">
        <li v-for="(a, i) in result.next_actions" :key="i">{{ a.text }}</li>
      </ul>
      <p v-else class="meta">暂无下一步建议。</p>
    </section>
    <section>
      <h3>核心事实</h3>
      <div class="topic-scroll">
        <div v-for="(f, i) in result.core_facts" :key="i" class="entry">
          <span class="tag">客观事实</span>
          <p>{{ f.text }}</p>
          <DecisionSources :refs="f.source_refs" :snapshot="snapshot" @view="view" />
        </div>
      </div>
      <p v-if="!result.core_facts.length">暂无已核实的事实。</p>
    </section>
    <section>
      <h3>冲突点</h3>
      <div class="topic-scroll">
        <div v-for="(c, i) in result.conflicts" :key="i" class="entry entry-conflict">
          <h4>{{ c.topic }}</h4>
          <p>{{ c.summary }}</p>
          <div class="conflict-sides">
            <div>
              <strong>观点 A</strong>
              <p>{{ c.side_a }}</p>
              <DecisionSources :refs="c.side_a_refs" :snapshot="snapshot" @view="view" />
            </div>
            <div>
              <strong>观点 B</strong>
              <p>{{ c.side_b }}</p>
              <DecisionSources :refs="c.side_b_refs" :snapshot="snapshot" @view="view" />
            </div>
          </div>
        </div>
      </div>
      <p v-if="!result.conflicts.length">未发现有双方出处支持的冲突。</p>
    </section>
    <section>
      <h3>前置缺口</h3>
      <ul v-if="result.missing_info_gaps.length" class="topic-scroll">
        <li v-for="(g, i) in result.missing_info_gaps" :key="i">{{ g }}</li>
      </ul>
      <p v-else>暂无需要补充的前置条件。</p>
    </section>
    <section>
      <h3>支持依据</h3>
      <div class="topic-scroll">
        <div v-for="(e, i) in result.supporting_evidence" :key="i" class="entry">
          <p>{{ e.text }}</p>
          <DecisionSources :refs="e.source_refs" :snapshot="snapshot" @view="view" />
        </div>
      </div>
      <p v-if="!result.supporting_evidence.length">暂无可核对的支持依据。</p>
    </section>
  </article>
</template>
