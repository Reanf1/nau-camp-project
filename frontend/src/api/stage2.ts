import { get, request } from './client'
import type { Document, Meeting, MeetingFields } from '../types/stage1'
import type { AllocationConfirm, AllocationsOut, ChangeOut, FactOut, Manual, Migrate, ProjectCreate,
  ProjectDetail, ProjectEdit, ProjectOut, Resolve, ReviewOut, SpeechConfirm, SpeechOut, TaskOut } from '../types/stage2'

const project = (id: number) => '/v1/projects/' + id
const meeting = (id: number) => '/v1/meetings/' + id
const reviews = (pid: number, mid: number) => project(pid) + '/meetings/' + mid + '/reviews'
const post = <T>(url: string, data?: unknown) => request<T>({ method: 'POST', url, data, timeout: 120_000 })

export const listProjects = () => get<ProjectOut[]>('/v1/projects')
export const getProject = (id: number) => get<ProjectDetail>(project(id))
export const createProject = (data: ProjectCreate) => post<ProjectOut>('/v1/projects', data)
export const editProject = (id: number, data: ProjectEdit) => request<ProjectOut>({ method: 'PATCH', url: project(id), data })
export const deleteProject = (id: number) => request<ProjectOut>({ method: 'DELETE', url: project(id) })
export const getTasks = (id: number) => get<TaskOut[]>(project(id) + '/tasks')
export const getFacts = (id: number) => get<FactOut[]>(project(id) + '/facts')
export const getHistory = (id: number) => get<ChangeOut[]>(project(id) + '/history')
export const getTaskHistory = (id: number) => get<ChangeOut[]>('/v1/tasks/' + id + '/history')
export const manualChange = (id: number, data: Manual) => post<TaskOut | FactOut>(project(id) + '/manual-changes', data)
export const migrateTask = (tid: number, data: Migrate) => post<TaskOut>('/v1/tasks/' + tid + ':migrate', data)
export const getAllocations = (mid: number) => get<AllocationsOut>(meeting(mid) + '/allocations')
export const suggestAllocations = (mid: number) => post<AllocationsOut>(meeting(mid) + '/allocations:suggest')
export const confirmAllocations = (mid: number, data: AllocationConfirm) => post<AllocationsOut>(meeting(mid) + '/allocations:confirm', data)
export const latestReview = (pid: number, mid: number) => get<ReviewOut | null>(reviews(pid, mid) + '/latest')
export const generateReview = (pid: number, mid: number) => post<ReviewOut>(reviews(pid, mid) + ':generate')
export const resolveReview = (rid: number, data: Resolve) => post<ReviewOut>('/v1/project-reviews/' + rid + ':resolve', data)

export const createAudioMeeting = (fields: MeetingFields & { project_id?: number }) => post<Meeting>('/v1/meetings', { ...fields, input_mode: 'audio' })
export const listJobs = (mid: number) => get<SpeechOut[]>(meeting(mid) + '/audio/jobs')
export const getJob = (jid: number) => get<SpeechOut>('/v1/speech/jobs/' + jid)
export const audioUrl = (jid: number) => '/api/v1/speech/jobs/' + jid + '/audio'
export const retryJob = (jid: number) => post<SpeechOut>('/v1/speech/jobs/' + jid + ':transcribe')
export const confirmJob = (mid: number, jid: number, data: SpeechConfirm) => post<Document>(meeting(mid) + '/audio/' + jid + ':confirm', data)
export function uploadAudio(mid: number, file: File, requestId: string, duration?: number) {
  const data = new FormData()
  data.append('file', file)
  data.append('request_id', requestId)
  if (duration !== undefined) data.append('duration_seconds', String(duration))
  return post<SpeechOut>(meeting(mid) + '/audio', data)
}
