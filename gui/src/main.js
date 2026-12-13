import { createApp } from 'vue'
import { ElMessage } from 'element-plus'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import 'element-plus/theme-chalk/dark/css-vars.css'
import SvgIcon from '@/components/SvgIcon/index.vue'
import { applyRestoredPreferences } from '@/utils/restorePreferences'
import '@/assets/main.scss'

async function mount() {
  const warning = await applyRestoredPreferences()
  const { default: App } = await import('./App.vue')
  const app = createApp(App)
  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component)
    app.component(`ele-${key}`, component)
  }
  app.component('SvgIcon', SvgIcon)
  app.mount('#app')
  if (warning) ElMessage.warning(warning)
}

mount()
