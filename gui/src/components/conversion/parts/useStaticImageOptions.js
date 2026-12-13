import { computed } from 'vue'
import { staticImageDefaults } from '@/utils/parameters'

// Count only still-image pairs. PDF -> JPG and slide archives have separate
// encoders, even in a mixed batch with the very same target extension.
export function useStaticImageOptions(summary, form) {
  return computed(() => {
    const { staticImages, requiredNativeImages, staticTargets } = summary.value
    if (!staticImages) return { count: 0, options: {} }
    const canChoose = requiredNativeImages < staticImages
    const native = !canChoose || form.staticImageMode === 'native'
    const webp = native && staticTargets.has('webp')
    const quality = native && (staticTargets.has('jpg') || (webp && !form.staticWebpLossless))
    const matte = native && (staticTargets.has('jpg') || staticTargets.has('bmp'))
    const background = form.staticImageBackground || staticImageDefaults.staticImageBackground
    const issue = quality && (!Number.isInteger(form.staticImageQuality) || form.staticImageQuality < 1 || form.staticImageQuality > 100) ? '静态图片质量应为 1 至 100 的整数' : ''
    return {
      count: native ? staticImages : requiredNativeImages,
      canChoose,
      webp,
      quality,
      matte,
      background,
      issue,
      adjustable: canChoose || webp || quality || matte,
      options: {
        staticImageMode: native ? 'native' : 'auto',
        ...(quality ? { staticImageQuality: form.staticImageQuality } : {}),
        ...(webp ? { staticWebpLossless: form.staticWebpLossless === true } : {}),
        ...(matte ? { staticImageBackground: background } : {})
      }
    }
  })
}
