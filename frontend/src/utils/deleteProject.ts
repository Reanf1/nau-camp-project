import { deleteProject } from '../api/stage2'
import type { ProjectOut } from '../types/stage2'
import { ask } from './decisions'

export async function confirmDeleteProject(project: ProjectOut) {
  if (await ask({ title: '删除项目？', message: '删除「' + project.name + '」后，项目将从列表移除，待审批建议和事项归属将失效。原会议记录、逐字稿和纪要均保留。', accept: '确认删除', danger: true }) !== 'accept') return false
  await deleteProject(project.id)
  return true
}
