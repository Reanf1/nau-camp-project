import { createRouter, createWebHistory } from 'vue-router'
import MeetingsView from '../views/MeetingsView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/meetings' },
    { path: '/meetings', name: 'meetings', component: MeetingsView },
    { path: '/meetings/new', redirect: { path: '/meetings', query: { create: '1' } } },
    { path: '/meetings/:id(\\d+)', name: 'workbench', component: () => import('../views/MeetingWorkbenchView.vue') },
    ...[
      { path: '/projects', title: '项目跟进', phase: '阶段二' },
      { path: '/topics', title: '决策分析', phase: '阶段三' },
    ].map(({ path, title, phase }) => ({
      path, component: () => import('../views/ModulePlaceholder.vue'), props: { title, phase },
    })),
  ],
  scrollBehavior: () => ({ top: 0 }),
})
