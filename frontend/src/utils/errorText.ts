// 业务编号留给调用方判断；界面只说明发生了什么、可以怎么处理。
const messages: Record<number, string> = {
  40901: '纪要已在其他地方更新，请重新载入后再试',
  40902: '纪要正在生成，请稍后再试',
  41500: '请选择 UTF-8 编码的 .txt 文本文件',
  42200: '请检查填写的内容后再试',
  42212: '这处引用与原文不符，请重新选择出处',
  42901: '使用人数较多，请稍后再试',
  50201: '暂时没能整理好这段原文，请重试',
  50301: '服务暂时不可用，请稍后再试',
  50401: '处理时间较长，请稍后再试',
  50000: '暂时无法完成操作，请稍后再试',
}

export function userErrorText(message: string, code = 0, fallback = '操作未成功，请重试') {
  if (messages[code]) return messages[code]
  const clean = message.replace(/\s*·\s*排查编号.*$/u, '').replace(/\s*·\s*\d{5}\s*$/u, '').trim()
  return /[\u3400-\u9fff]/u.test(clean) ? clean : fallback
}
