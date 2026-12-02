import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import ReceivingView from '@/views/ReceivingView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 按箱收料专用入口：必须放在通用 /:moduleKey 之前（静态路径优先级本就更高，显式注册更清晰）
    { path: '/receiving', name: 'receiving', component: ReceivingView },
    // 兼容以模块 key 或常见别名直接访问的情况，统一进入专用收料工作台
    { path: '/box_receiving', redirect: '/receiving' },
    { path: '/box-receiving', redirect: '/receiving' },
    { path: '/sample_receiving', redirect: '/receiving' },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
