import { get, request } from './client'
import type { Document, DocumentVersions } from '../types/stage1'
import type { BackgroundTaskDetail, BackgroundTaskOut, BackgroundTasksOut, TaskResults, StaleResolution, TaskEdit, ConclusionEdit, AllocationConfirm, AllocationsOut, ConclusionOut, ConclusionPayload, EventOut, ProjectCreate,
  ProjectDetail, ProjectEdit, ProjectOut, ProjectProgress, SpeechConfirm, SpeechOut, TaskOut, TaskPayload } from '../types/stage2'

const project = (id: number) => '/v1/projects/' + id
const meeting = (id: number) => '/v1/meetings/' + id
const post = <T>(url: string, data?: unknown) => request<T>({ method: 'POST', url, data, timeout: 120_000 })

export const listProjects = () => get<ProjectOut[]>('/v1/projects')
export const getProject = (id: number) => get<ProjectDetail>(project(id))
export const createProject = (data: ProjectCreate) => post<ProjectOut>('/v1/projects', data)
export const editProject = (id: number, data: ProjectEdit) => request<ProjectOut>({ method: 'PATCH', url: project(id), data })
export const deleteProject = (id: number) => request<ProjectOut>({ method: 'DELETE', url: project(id) })
export const getTasks = (id: number) => get<TaskOut[]>(project(id) + '/tasks')
export const getConclusions = (id: number) => get<ConclusionOut[]>(project(id) + '/conclusions')
export const createTask = (pid: number, data: TaskPayload) => post<TaskOut>(project(pid) + '/tasks', data)
export const editTask = (pid: number, id: number, data: TaskEdit) => request<TaskOut>({ method: 'PATCH', url: project(pid) + '/tasks/' + id, data })
export const deleteTask = (pid: number, id: number) => request<TaskOut>({ method: 'DELETE', url: project(pid) + '/tasks/' + id })
export const createConclusion = (pid: number, data: ConclusionPayload) => post<ConclusionOut>(project(pid) + '/conclusions', data)
export const editConclusion = (pid: number, id: number, data: ConclusionEdit) => request<ConclusionOut>({ method: 'PATCH', url: project(pid) + '/conclusions/' + id, data })
export const deleteConclusion = (pid: number, id: number) => request<ConclusionOut>({ method: 'DELETE', url: project(pid) + '/conclusions/' + id })
export const linkMeeting = (pid: number, meeting_id: number) => post<ProjectDetail>(project(pid) + '/meetings', { meeting_id })
export const unlinkMeeting = (pid: number, mid: number) => request<ProjectDetail>({ method: 'DELETE', url: project(pid) + '/meetings/' + mid })
export const getHistory = (id: number) => get<EventOut[]>(project(id) + '/history')
export const getTaskHistory = (id: number) => get<EventOut[]>('/v1/tasks/' + id + '/history')
export const getConclusionHistory = (id: number) => get<EventOut[]>('/v1/conclusions/' + id + '/history')
export const getProjectProgress = (mid: number, project_id?: number) =>
  request<ProjectProgress>({ url: meeting(mid) + '/project-progress', params: { project_id } })
export const getAllocations = (mid: number) => get<AllocationsOut>(meeting(mid) + '/allocations')
export const listBackgroundTasks = () => get<BackgroundTasksOut>('/v1/background-tasks')
export const getBackgroundTask = <K extends keyof TaskResults>(id: number) => get<BackgroundTaskDetail<K>>('/v1/background-tasks/' + id)
const enqueue = (url: string, data?: FormData) => request<BackgroundTaskOut>({ method: 'POST', url, data, params: { background: true }, timeout: 120_000 })
export const resolveStaleItem = (pid: number, data: StaleResolution) => post<ProjectDetail>(project(pid) + '/stale-items:resolve', data)
export const suggestAllocations = (mid: number) => enqueue(meeting(mid) + '/allocations:suggest')
export const confirmAllocations = (mid: number, data: AllocationConfirm) => post<AllocationsOut>(meeting(mid) + '/allocations:confirm', data)
export const listJobs = (mid: number) => get<SpeechOut[]>(meeting(mid) + '/audio/jobs')
export const getJob = (jid: number) => get<SpeechOut>('/v1/speech/jobs/' + jid)
export const audioUrl = (jid: number) => '/api/v1/speech/jobs/' + jid + '/audio'
export const retryJob = (jid: number) => enqueue('/v1/speech/jobs/' + jid + ':transcribe')
export const confirmJob = (mid: number, jid: number, data: SpeechConfirm, versions: DocumentVersions) =>
  post<Document>(meeting(mid) + '/audio/' + jid + ':confirm', { ...data, ...versions })
export function uploadAudio(mid: number | undefined, file: File, requestId: string, duration?: number) {
  const data = new FormData()
  data.append('file', file)
  data.append('request_id', requestId)
  if (duration !== undefined) data.append('duration_seconds', String(duration))
  return enqueue(mid === undefined ? '/v1/speech/transcribe' : meeting(mid) + '/audio', data)
}
