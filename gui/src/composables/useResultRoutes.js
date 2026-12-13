import { computed } from 'vue'
import { toolById } from '@/config/tools'
import { getResultRoutes } from '@/utils/resultRouting.mjs'
import { conversionDirections } from '@/utils/conversionDirections'
import { useCapabilities } from './useCapabilities'
import { isToolEnabled } from './useToolRegistry'

// A direction is a choice within the existing conversion route. Keep just
// one receiver and one set of input rules, including for saved old links.
function withDirections(plans, missing = {}) {
  const general = plans.find((item) => item.route.id === 'conversion/universal')
  if (!general || general.skippedCount || !general.route.sources?.length) return plans
  const quick = []
  const others = []
  for (const choice of conversionDirections) {
    if (!general.route.sources.every((ext) => choice.sources.includes(ext))) continue
    if (choice.target === 'pdf' && general.route.sources.some((ext) => typeof missing?.[ext] === 'string')) continue
    const item = {
      ...general,
      key: general.key + ':' + choice.id,
      direction: choice.id,
      route: { ...general.route, label: choice.label, description: '在转换中心核对文件、页码和输出设置。已有队列需确认接收。' }
    }
    if (['png', 'jpg'].includes(choice.target)) others.push(item)
    else quick.push(item)
  }
  return [...quick, ...plans, ...others]
}

function dependencyFor(route, available) {
  const preferred = available[route.dependency]
  const alternative = available[route.alternativeDependency]
  if (route.id === 'conversion/universal' && route.dependency) {
    if (route.sources.some((ext) => preferred?.nativeImages?.[ext]?.length)) return { available: true }
    if (alternative?.officePdfInputs && !route.sources.some((ext) => alternative.officePdfInputs.includes(ext))) return preferred
  }
  return alternative?.available ? alternative : preferred
}

export function useResultRoutes(assets) {
  const { state: capabilities, loadCapabilities } = useCapabilities()
  const plans = computed(() => getResultRoutes(assets.value, { summariesOnly: true }))
  const routes = computed(() =>
    withDirections(
      plans.value.map((plan) => {
        const tool = toolById(plan.route.tool)
        const disabled = !tool || !isToolEnabled(tool)
        const dependency = dependencyFor(plan.route, capabilities.capabilities)
        let unavailable = ''
        if (disabled) unavailable = '请先在工具与能力中启用'
        else if (plan.route.dependency && capabilities.loading) unavailable = '正在检测依赖'
        else if (dependency?.available === false) unavailable = dependency.detail || '所需依赖不可用'
        return { ...plan, key: plan.route.id, toolName: tool?.name || '', disabled, unavailable, dependency }
      }),
      capabilities.capabilities?.libreoffice?.missingOfficeComponents
    )
  )
  return { routes, capabilities, loadCapabilities }
}
