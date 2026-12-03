// 字典选项保留字符串键，项目选项保留数字 ID，提交时无需用显示文字反查。
export const namedOptions = (rows: readonly { id: number; name: string }[]) =>
  rows.map(row => ({ value: row.id, label: row.name }))

export const labelOptions = (labels: Record<string, string>) =>
  Object.entries(labels).map(([value, label]) => ({ value, label }))
