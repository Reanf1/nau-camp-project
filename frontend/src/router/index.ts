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
    { path: '/topics', component: () => import('../views/ModulePlaceholder.vue'), props: { title: '决策分析', phase: '阶段三' } },
  ],
  scrollBehavior: () => ({ top: 0 }),
})
