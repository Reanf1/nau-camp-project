import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { createApp } from 'vue'

import App from './App.vue'

import 'element-plus/dist/index.css'
import './styles/main.css'

createApp(App).use(ElementPlus, { locale: zhCn }).mount('#app')
