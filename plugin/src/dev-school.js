const home = process.env.DSH_HOME ?? ''
const dev = process.env.ALCOR_DEV !== undefined || /(^|[/\\])DSH-Dev([/\\]|$)/i.test(home)
// A Dev host never starts a credentialed MCP process, even with legacy settings.
export function schoolMode() { return dev?'mock':'daily' }
export function schoolDenied(name) {
  if (dev && name.startsWith('mcp__elearning__')) return '请在正式版授权后使用开发环境中的课程入口。'
}

export const course = {id:'1001',name:'DEV · 软件工程'}
// Deliberately separate from submit_assignment: never accepts files, real IDs or credentials.
export function simulateSubmission(previous) {
  if (!dev) throw Error('仅限开发环境。')
  return {course:course.name,assignment:'DEV · 测试作业',attempt:previous+1,simulated:true}
}
