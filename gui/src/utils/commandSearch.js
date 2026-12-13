import { conversionDirections } from './conversionDirections'
import { actionKey } from './toolTargets'

// 搜索、收藏和首页共用同一套动作标识。收藏整个工具不等于收藏所有子功能。
export function commandsForTools(tools) {
  return tools.flatMap((tool) => [
    {
      key: tool.id,
      name: tool.name,
      desc: tool.desc,
      target: { tool: tool.id },
      icon: tool.icon,
      hue: tool.hue,
      keywords: tool.points || []
    },
    ...(tool.features || []).map((feature) => ({
      key: tool.id + ':' + feature.id,
      name: feature.label,
      desc: tool.name,
      target: { tool: tool.id, feature: feature.id },
      icon: tool.icon,
      hue: tool.hue,
      keywords: feature.keywords || [],
      featured: feature.featured
    })),
    ...(tool.id === 'conversion' && tool.features?.some((feature) => feature.id === 'universal')
      ? conversionDirections.map(({ id, label, keywords }) => {
          const target = { tool: tool.id, feature: 'universal', direction: id }
          return { key: actionKey(target), target, name: label, desc: '转换中心 · 预选方向', keywords, icon: tool.icon, hue: tool.hue }
        })
      : [])
  ])
}

const normalize = (s) =>
  String(s || '')
    .normalize('NFKC')
    .toLowerCase()
const compact = (s) => normalize(s).replace(/[\s·/\\_-]+/g, '')

function relevance(item, phrase, words) {
  const name = compact(item.name)
  if (item.target?.direction) {
    const request = phrase.replace(/转换(?:为|成|到)?|转[成为到]?|→|>|to|2/, '转')
    if (name === request || item.keywords.includes(request)) return -1
  }
  if (name === phrase) return 0
  if (name.startsWith(phrase)) return 1
  const aliases = item.keywords.map(compact)
  if (aliases.includes(phrase)) return 2
  if (name.includes(phrase)) return 3
  if (words.every((word) => name.includes(word))) return 4
  const fields = [name, compact(item.desc), ...aliases]
  if (words.every((word) => fields.some((field) => field.includes(word)))) return item.target?.feature ? 5 : 6
  return Infinity
}

export function findCommands(commands, query, favorites, recents) {
  const phrase = compact(query)
  // “合并 PDF”“PDF合并”和“ＰＤＦ 合并”都可以匹配“合并 PDF”。
  const words = normalize(query).match(/[a-z0-9]+|[^\sa-z0-9·/\\_-]+/g) || []
  const pinned = new Map(favorites.map((key, index) => [key, index]))
  const recent = new Map(recents.map((entry, index) => [actionKey(entry), index]))
  const ranked = commands
    .map((item) => ({
      ...item,
      score: phrase ? relevance(item, phrase, words) : 0,
      favorite: pinned.has(item.key),
      pinRank: pinned.get(item.key) ?? Infinity,
      recentRank: recent.get(item.key) ?? Infinity
    }))
    .filter((item) => Number.isFinite(item.score))
  return ranked.sort((a, b) => a.score - b.score || a.pinRank - b.pinRank || a.recentRank - b.recentRank)
}
