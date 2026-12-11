import { computed, nextTick, ref, type Ref } from 'vue'
import { useRoute } from 'vue-router'
import type MinutesEditor from '../components/MinutesEditor.vue'
import type TranscriptPane from '../components/TranscriptPane.vue'
import type { Minutes, Ref as Source } from '../types/stage1'
import type { ProjectRef } from '../types/stage2'
import { citedMinute, sourceKey, toggleSource, type ActiveSource, type MinutesDraft, type Target } from './minutesDraft'
import { querySource } from './project'

// 归属、进度页只读核对原文。连续点击时，较早返回的历史原文不能夺走焦点。
export function useProjectSources(id: number, projectPane: Ref<InstanceType<typeof TranscriptPane> | undefined>) {
  const projectButton = ref<string | null>(null)
  let sourceRequest = 0
  function clearProjectSource() {
    ++sourceRequest
    projectButton.value = null
    projectPane.value?.clearHighlight()
  }
  async function showProjectSource(button: string, source: ProjectRef) {
    const deselect = projectButton.value === button
    clearProjectSource()
    if (deselect) return
    const turn = sourceRequest
    projectButton.value = button
    const shown = await projectPane.value?.display(source.document_id, source, source.meeting_id ?? id)
    if (turn !== sourceRequest) return
    if (!shown) projectButton.value = null
    else if (window.matchMedia('(max-width: 880px)').matches) projectPane.value?.scrollToSource()
  }
  function returnToItem() {
    const button = projectButton.value && document.getElementById(projectButton.value)
    if (button) {
      button.focus({ preventScroll: true })
      button.scrollIntoView({ behavior: 'smooth', block: 'center' })
    }
  }

  return { projectButton, clearProjectSource, showProjectSource, returnToItem }
}

export function useMinuteSources(
  id: number, draft: Ref<MinutesDraft | undefined>, minutes: Ref<Minutes | null>,
  busy: Ref<boolean>, canReveal: () => boolean,
) {
  const route = useRoute()
  const pane = ref<InstanceType<typeof TranscriptPane>>()
  const editor = ref<InstanceType<typeof MinutesEditor>>()
  const target = ref<Target | null>(null)
  const citedItem = ref<Target>()
  const active = ref<ActiveSource | null>(null)
  let selection = 0
  let pendingKey: Target | null = null
  const sourceQuery = computed(() => querySource(route.query))
  const focusSource = computed(() => route.query.focus === 'source' && !!sourceQuery.value)

  // 同一路径的不同查询参数不会重建页面，等待原文面板挂载后再按版本和码点定位。
  async function revealCitation() {
    const source = sourceQuery.value, item = route.query.item, panel = pane.value
    if ((!source && !item) || !canReveal()) return
    const turn = ++selection
    const found = draft.value && citedMinute(draft.value, item, source)
    active.value = found?.link ?? null
    citedItem.value = found?.target
    await nextTick()
    if (turn !== selection || panel !== pane.value) return
    const excerpt = source ?? found?.link?.source
    // 单列布局只有一个落点。「查看出处」停在原句，会议名称链接停在纪要卡片。
    const centerExcerpt = focusSource.value && window.matchMedia('(max-width: 880px)').matches
    const shown = excerpt && await panel?.display(excerpt.document_id, excerpt, found ? id : undefined, centerExcerpt)
    if (turn === selection && found && !(centerExcerpt && shown)) editor.value?.revealItem(found.target)
  }

  function resetLink(key?: Target) {
    if (key !== undefined && key !== target.value && key !== pendingKey && key !== active.value?.target) return
    ++selection
    citedItem.value = undefined
    pendingKey = null
    target.value = null
    active.value = null
    pane.value?.clearHighlight()
  }
  async function bind(key: Target) {
    resetLink()
    const turn = selection
    pendingKey = key
    if (await pane.value?.startPicking() && turn === selection && !busy.value) target.value = key
  }
  async function show(link: ActiveSource) {
    const next = toggleSource(active.value, link)
    resetLink()
    if (!next) return
    const turn = selection
    // 先锁定左侧，历史原文加载期间再次点击也能取消这次跳转。
    active.value = next
    if (!(await pane.value?.display(link.source.document_id, link.source)) && turn === selection) resetLink()
  }
  function pick(source: Source) {
    const key = target.value
    if (!draft.value || key === null || source.document_id !== minutes.value?.document_id) return
    const refs = key === 'summary' ? draft.value.summary_source_refs : draft.value.rows.find(row => row.id === key)?.source_refs
    if (!refs) return resetLink()
    let index = refs.findIndex(old => sourceKey(old) === sourceKey(source))
    if (index < 0) index = refs.push(source) - 1
    void show({ target: key, index, source: refs[index] })
  }

  return { pane, editor, target, citedItem, active, sourceQuery, focusSource, revealCitation, resetLink, bind, show, pick }
}
