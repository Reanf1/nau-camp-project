import { computed, inject, ref, type Ref } from 'vue'
import { ApiError, errorText } from '../api/client'
import { replaceDocument } from '../api/stage1'
import type AudioProofreadPanel from '../components/AudioProofreadPanel.vue'
import type TranscriptInput from '../components/TranscriptInput.vue'
import type { Document, Minutes } from '../types/stage1'
import { ask, askDraft } from './decisions'
import { limitsKey, newTranscript, validatedSource, type TranscriptForm } from './transcript'
import { documentVersions } from './workbench'

interface EditorContext {
  latest: Ref<Document | undefined>
  minutes: Ref<Minutes | null>
  saved: Readonly<Ref<boolean>>
  operation: Ref<string>
  docInput: Ref<InstanceType<typeof TranscriptInput> | undefined>
  docAudio: Ref<InstanceType<typeof AudioProofreadPanel> | undefined>
  onSaved: (fromAudio: boolean) => Promise<void>
  feedback: (cause: unknown) => void
}

export function useMeetingDocumentEditor(id: number, context: EditorContext) {
  const { latest, minutes, saved, operation, docInput, docAudio, onSaved, feedback } = context
  const limits = inject(limitsKey)
  const docEditor = ref(false), docSource = ref(newTranscript()), docError = ref(''), requireConfirm = ref(false)
  const docConflict = ref(false)
  let versions = documentVersions(latest.value, minutes.value)
  const docBusy = computed(() => !!operation.value || docSource.value.reading || !!docAudio.value?.busy)
  const docDirty = computed(() => {
    if (!docEditor.value) return false
    if (docSource.value.mode === 'audio') return !!docAudio.value?.hasFile
    if (docSource.value.mode === 'file') return !!docSource.value.file
    return docSource.value.text !== latest.value?.raw_text
  })
  const canSaveDocument = computed(() => !docBusy.value && !docConflict.value && docDirty.value &&
    (docSource.value.mode !== 'audio' || !!docAudio.value?.ready))

  function editDocument() {
    if (!latest.value) return
    reviewDocument(latest.value, minutes.value)
    docSource.value = newTranscript(latest.value.raw_text)
    docError.value = ''
    requireConfirm.value = false
    docEditor.value = true
  }
  function reviewDocument(doc: Document, copy: Minutes | null) {
    // 只在开始编辑或用户主动核对后更新依据，避免后台刷新放行旧稿。
    versions = documentVersions(doc, copy)
    docConflict.value = false
  }
  async function switchDocMode(mode: TranscriptForm['mode']) {
    if (docBusy.value) return false
    if (docDirty.value && await ask({ title: '切换原文来源？', message: '切换后将放弃当前来源的未保存修改。',
      accept: '放弃并切换', cancel: '继续编辑' }) !== 'accept') return false
    docSource.value = { ...newTranscript(latest.value?.raw_text), mode }
    return true
  }
  async function saveDocument() {
    if (docBusy.value || !latest.value) return false
    if (!docDirty.value) {
      docEditor.value = false
      return true
    }
    if (!canSaveDocument.value) return false
    docError.value = ''
    try {
      const source = docSource.value.mode === 'audio' ? docAudio.value?.draftProof()
        : validatedSource(docSource.value, limits?.value?.t1_max_chars, limits?.value?.max_doc_upload_mb)
      if (!source) return false
      operation.value = 'document'
      const confirm = saved.value || requireConfirm.value
      if (confirm && await ask({ title: '保存新版原文？', message: '已有纪要将标记为待重新生成，历史出处仍保留。',
        accept: '确认保存新版', cancel: '继续编辑' }) !== 'accept') return false
      latest.value = await replaceDocument(id, source, confirm, versions)
      docEditor.value = false
      await onSaved('speech_job_id' in source)
      return true
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === 40908) requireConfirm.value = true
      if (docEditor.value && cause instanceof ApiError && cause.code === 40901) docConflict.value = true
      else if (docEditor.value) {
        docError.value = errorText(cause)
        if (!operation.value || (cause instanceof ApiError && cause.code === 42210)) void docInput.value?.focusInput()
      } else feedback(cause)
      return false
    } finally {
      operation.value = ''
    }
  }
  async function closeDocument() {
    if (docBusy.value) return
    if (docDirty.value) {
      const canSave = canSaveDocument.value
      const choice = canSave ? await askDraft() : await ask({ title: '放弃原文草稿？', message: docConflict.value ? '关闭后将放弃未保存的原文。' : '当前录音还没有可保存的校对原文。',
        accept: '放弃并关闭', cancel: '继续编辑' })
      if (choice === 'cancel') return
      if (canSave && choice === 'accept') {
        await saveDocument()
        return
      }
    }
    docEditor.value = false
  }

  return {
    docEditor, docSource, docError, requireConfirm, docBusy, docDirty, canSaveDocument,
    editDocument, switchDocMode, saveDocument, closeDocument, docConflict, reviewDocument,
  }
}
