import { directionById } from './conversionDirections'

// Shared by live navigation, old favourites and recent actions. The original
// records need no destructive migration when a tool moves to another section.
const LEGACY_ROUTES = {
  'image:convert': { tool: 'conversion', feature: 'universal' },
  'image:pdf': { tool: 'conversion', feature: 'images-pdf' },
  'pdf:image': { tool: 'conversion', feature: 'universal', direction: 'pdf-png' },
  'pdf:word': { tool: 'conversion', feature: 'universal', direction: 'pdf-docx' },
  'video:convert': { tool: 'conversion', feature: 'universal' },
  'webauto:export': { tool: 'webauto', feature: 'collect' }
}

export function currentTarget(tool, feature = '', direction = '') {
  const key = tool + ':' + feature
  if (Object.prototype.hasOwnProperty.call(LEGACY_ROUTES, key)) return LEGACY_ROUTES[key]
  if (key === 'conversion:universal' && directionById(direction)) return { tool, feature, direction }
  return { tool, feature }
}

export function actionKey({ tool, feature, direction }) {
  return [tool, feature, direction].filter(Boolean).join(':')
}

export function currentActionKey(key) {
  const route = Object.prototype.hasOwnProperty.call(LEGACY_ROUTES, key) && LEGACY_ROUTES[key]
  return route ? actionKey(route) : key
}
