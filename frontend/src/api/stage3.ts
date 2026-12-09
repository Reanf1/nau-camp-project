import { get, postAudio, request } from './client'
import type {
  AskDecision,
  DecisionAnswerOut,
  DecisionProgress,
  MaterialCreate,
  MaterialEdit,
  MaterialOut,
  QuestionAudioOut,
  ReadAnswer,
  RevisionOut,
  TopicCreate,
  TopicEdit,
  TopicOut
} from '../types/stage3'

export { getCapabilities } from './stage1'
const topics = '/v1/topics'
const topic = (id: number) => topics + '/' + id
const material = (id: number) => '/v1/materials/' + id
export const listTopics = () => get<TopicOut[]>(topics)
export const getTopic = (id: number) => get<TopicOut>(topic(id))
export const createTopic = (data: TopicCreate) => request<TopicOut>({ method: 'POST', url: topics, data })
export const editTopic = (id: number, data: TopicEdit) =>
  request<TopicOut>({ method: 'PATCH', url: topic(id), data })
export const deleteTopic = (id: number) => request<TopicOut>({ method: 'DELETE', url: topic(id) })
export const listMaterials = (id: number) => get<MaterialOut[]>(topic(id) + '/materials')
export const createMaterial = (id: number, data: MaterialCreate) =>
  request<MaterialOut>({ method: 'POST', url: topic(id) + '/materials', data })
export const editMaterial = (id: number, data: MaterialEdit) =>
  request<MaterialOut>({ method: 'PATCH', url: material(id), data })
export const archiveMaterial = (id: number) => request<MaterialOut>({ method: 'DELETE', url: material(id) })
export const getRevision = (id: number, version: number) =>
  get<RevisionOut>(material(id) + '/revisions/' + version)
export function uploadMaterial(
  topicId: number,
  file: File,
  title: string,
  kind: MaterialOut['kind'],
  existing?: Pick<MaterialOut, 'id' | 'current_version'>
) {
  const data = new FormData()
  data.append('file', file)
  if (title.trim()) data.append('title', title.trim())
  data.append('kind', kind)
  if (existing) data.append('expected_version', String(existing.current_version))
  const url = existing ? material(existing.id) + '/upload' : topic(topicId) + '/materials/upload'
  return request<MaterialOut>({ method: 'POST', url, data, timeout: 120_000 })
}
export function askDecision(id: number, data: AskDecision, background: false): Promise<DecisionAnswerOut>
export function askDecision(id: number, data: AskDecision, background?: true): Promise<DecisionProgress>
export function askDecision(id: number, data: AskDecision, background = true) {
  return request<DecisionProgress | DecisionAnswerOut>({
    method: 'POST',
    url: topic(id) + '/decisions',
    data,
    params: { background },
    timeout: 120_000
  })
}
export const getDecisionProgress = (id: number, rid: string) =>
  get<DecisionProgress>(topic(id) + '/decisions/requests/' + encodeURIComponent(rid))
export const listDecisions = (id: number) => get<DecisionAnswerOut[]>(topic(id) + '/decisions')
export const getDecision = (id: number) => get<DecisionAnswerOut>('/v1/decisions/' + id)
export function uploadQuestion(id: number, file: File, requestId: string) {
  const data = new FormData()
  data.append('file', file)
  data.append('request_id', requestId)
  return request<QuestionAudioOut>({ url: topic(id) + '/question-audio', method: 'POST', data, timeout: 610_000 })
}
export const readAnswer = (data: ReadAnswer) => postAudio('/v1/speech/tts', data)
export function realtimeUrl(id: number) {
  const url = new URL('/api' + topic(id) + '/realtime', window.location.origin)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.href
}
