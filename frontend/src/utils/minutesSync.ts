export const minutesSyncKey = 'peixun:minutes-sync'

// 通知其他标签页重新核对纪要快照，不在浏览器存储会议正文。
export function notifyMinutesChanged() {
  try { window.localStorage?.setItem(minutesSyncKey, String(Date.now())) }
  catch { /* 浏览器禁用存储时，主题页仍会在重新显示时刷新。 */ }
}
