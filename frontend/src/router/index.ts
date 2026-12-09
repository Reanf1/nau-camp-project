import { createRouter, createWebHistory } from 'vue-router'
import MeetingsView from '../views/MeetingsView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/meetings' },
    { path: '/meetings', name: 'meetings', component: MeetingsView },
    { path: '/meetings/new', redirect: { path: '/meetings', query: { create: '1' } } },
    { path: '/meetings/:id(\\d+)', name: 'workbench', component: () => import('../views/MeetingWorkbenchView.vue') },
    { path: '/projects', name: 'projects', component: () => import('../views/ProjectsView.vue') },
    { path: '/projects/:id(\\d+)', name: 'project-detail', component: () => import('../views/ProjectDetailView.vue') },
    { path: '/topics', name: 'topics', component: () => import('../views/TopicsView.vue') },
    { path: '/topics/:id(\\d+)', name: 'topic-detail', component: () => import('../views/TopicWorkbenchView.vue') },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

const moduleTitles: Record<string, string> = { meetings: '会议纪要', projects: '项目跟进', topics: '决策分析' }
router.afterEach((to, _from, failure) => {
  if (failure) return
  const title = moduleTitles[to.path.split('/')[1] ?? '']
  document.title = title ? title + ' · 会议工作台' : '会议工作台'
})
