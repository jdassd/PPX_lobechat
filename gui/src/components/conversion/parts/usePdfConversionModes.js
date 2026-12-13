import { computed } from 'vue'

export function usePdfConversionModes(engine, analysis, pdfTargets, form) {
  const modes = computed(() => {
    const formats = pdfTargets.value
    const group = analysis.items.find((item) => item.extension === 'pdf')
    const supported = engine.available ? group?.engineTargets || [] : []
    const images = ['png', 'jpg', 'jpeg'].filter((target) => formats.has(target))
    return {
      word: formats.has('docx'),
      excel: formats.has('xlsx'),
      images: images.length > 0,
      wordEngine: supported.includes('docx'),
      excelEngine: supported.includes('xlsx'),
      imageEngine: images.every((target) => supported.includes(target))
    }
  })
  const issue = computed(() => {
    if (engine.loading || analysis.loading || !analysis.items.length) return ''
    const { word, excel, images, wordEngine, excelEngine, imageEngine } = modes.value
    if (((word && form.pdfWordMode === 'ocr') || (excel && form.pdfExcelMode === 'ocr')) && engine.localOcr?.available === false) return '缺少本地 OCR，请选择其它转换方式或检查应用组件'
    if (word && form.pdfWordMode === 'engine' && !wordEngine) return '当前引擎无法转为 Word，请改选本机处理方式'
    if (excel && form.pdfExcelMode === 'engine' && !excelEngine) return '当前引擎无法转为 Excel，请改选本机处理方式'
    if (images && form.pdfImageMode === 'engine' && !imageEngine) return '当前引擎无法输出所选图片格式，请改用指定分辨率'
    if (images && form.pdfImageMode === 'render' && (!Number.isInteger(form.pdfImageDpi) || form.pdfImageDpi < 72 || form.pdfImageDpi > 600)) return '逐页图片分辨率应为 72 到 600 之间的整数'
    return ''
  })
  // Do not attach settings from a different batch to the task or its workflow.
  const options = computed(() => ({
    ...(modes.value.word ? { pdfWordMode: form.pdfWordMode } : {}),
    ...(modes.value.word && form.pdfWordMode === 'ocr' ? { pdfOcrForce: form.pdfOcrForce === true } : {}),
    ...(modes.value.excel ? { pdfExcelMode: form.pdfExcelMode } : {}),
    ...(modes.value.images ? { pdfImageMode: form.pdfImageMode } : {}),
    ...(modes.value.images && form.pdfImageMode === 'render' ? { pdfImageDpi: form.pdfImageDpi } : {})
  }))
  return { modes, issue, options }
}
