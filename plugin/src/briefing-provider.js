import { randomUUID } from 'node:crypto'
import { schoolMode, course } from './dev-school.js'

const types = {announcement:'课程公告', assignment:'作业', quiz:'测验', grade:'单项成绩', course_grade:'课程总评', file:'课程文件'}
const ids = Object.keys(types)
const source = 'courses'
const simulation = 'dev-school'

function decision(payload, until) {
  const kind = payload.resource_type
  let content = (payload.body || '').trim()
  let summary = content.split('\n')[0]
  const action = ['assignment','quiz'].includes(kind)
  const skip = reason => ({selected:false,reason})
  if (action) {
    if (['submitted','graded','pending_review','completed'].includes(payload.submission_status)) return skip('已完成或已提交')
    if (['已处理','已关闭','当前受限'].includes(payload.availability)) return skip(payload.availability)
    const due = Date.parse(payload.due_at)
    const date = value => Number.isFinite(Date.parse(value))
      ? new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}) : '未设置'
    if (payload.submission_status!=='unsubmitted' || !content) return
    if (payload.availability==='可补交') summary = '已过按期截止时间，可补交'
    else if (Number.isFinite(due) && due<=Date.parse(until)) return skip('有效截止时间已过')
    else if (!Number.isFinite(due) && !Object.hasOwn(payload,'previous_due_at')) return
    else summary = (payload.availability==='尚未开放'?'尚未开放':'尚未提交')+'，截止北京时间 '+date(payload.due_at)
    if (Object.hasOwn(payload,'previous_due_at')) {
      summary = '截止时间变更（北京时间）'+date(payload.previous_due_at)+' → '+date(payload.due_at)
        +(payload.availability==='可补交'?'，可补交':'')
    }
  }
  if (kind==='grade') {
    if (payload.submission_status!=='graded') return skip('单项成绩尚未公布')
    if (payload.score==null && !payload.grade) return
    const label = row => row.score==null ? row.grade : row.score+(row.points_possible==null?'':' / '+row.points_possible)
    const before = payload.previous_grade
    summary = before ? '改分：'+label(before)+' → '+label(payload)
      : (payload.score==null?'已公布评分：':'已公布成绩：')+label(payload)
    content = [summary,content].filter(Boolean).join('\n\n')
  }
  if (content) return {selected:true,reason:'符合课程收录偏好',section:action?'action':'fyi',score:action?80:50,
    information_type:kind,category:action?'needs_action':'status_update',summary,content}
}

function decorate(row, until, models) {
  const payload = {...row.payload}
  const kind = payload.resource_type
  delete payload.briefing_decision
  delete payload.briefing_group
  payload.entity_id = String(payload.entity_id || row.source_id).replace(':grade:',':assignment:')
  const result = !models.includes(kind) && decision(payload,until)
  if (result) payload.briefing_decision = result
  if (kind==='file') payload.briefing_group = '课程文件更新'
  return {...row,payload}
}

export function briefingProvider(service) {
  async function current() {
    if (schoolMode()==='mock') return {accountId:simulation,arguments:{course_ids:[course.id]}}
    return service.briefingSource()
  }
  async function verify(account, generation) {
    const row = await current()
    if (!row || row.accountId!==account || service.generation!==generation || service.closed) throw Error('课程账号或连接已变化。')
    return row.arguments.course_ids
  }
  return {
    async sources({legacy_policy={},account_id,include_options=false}={}) {
      const generation = service.generation
      const row = await current()
      const catalog = {label:'eLearning',description:'课程动态',link_fields:['url'],incremental:true,sources:[]}
      if (!row) return catalog
      const allowed = await verify(row.accountId,generation)
      if (include_options && account_id!==row.accountId) throw Error('课程账号已变化。')
      const courses = include_options ? await service.courseOptions() : []
      if (JSON.stringify(await verify(row.accountId,generation))!==JSON.stringify(allowed)) throw Error('课程范围已变化。')
      const enabled = ids.filter(key => legacy_policy[key]!=='exclude')
      return {...catalog,sources:[{id:source,label:'复旦 eLearning',account_id:row.accountId,
        filters:[
          {key:'course_ids',label:'课程范围',lazy:true,options:courses.filter(c=>!allowed || allowed.includes(String(c.id))).map(c=>({id:String(c.id),label:c.name}))},
          {key:'resource_types',label:'收录偏好',options:ids.map(id=>({id,label:types[id]}))},
        ],
        models:ids.filter(key=>legacy_policy[key]==='model'),
        defaults:{...(allowed?{course_ids:allowed}:{}),resource_types:enabled}}]}
    },
    async fetch({source_id,account_id,since,until,offset,limit,cursors={},filters={},models=[]},signal) {
      signal.throwIfAborted()
      const generation = service.generation
      const allowed = await verify(account_id,generation)
      const courses = filters.course_ids ?? allowed
      const selected = filters.resource_types ?? ids
      if (source_id!==source || !selected.length || selected.some(id=>!Object.hasOwn(types,id)) ||
          courses && (!courses.length || courses.some(id=>!/^[0-9]+$/.test(id) || allowed && !allowed.includes(id)))) {
        throw Error('课程或内容类型不在当前允许范围内，请重新选择。')
      }
      const envelope = {source_id,account_id,next_offset:null,errors:[]}
      if (account_id===simulation) {
        const rows = selected.map(kind=>({source_id:'dev:'+kind,title:'DEV · '+types[kind],occurred_at:until,
          payload:{course_id:course.id,course_name:course.name,resource_type:kind,body:'本地模拟'+types[kind],
            submission_status:kind==='grade'?'graded':'unsubmitted',score:0,due_at:new Date(Date.parse(until)+86400000).toISOString()}}))
        return {...envelope,items:rows.map(row=>decorate(row,until,models))}
      }
      const args = {since,until,offset,limit:Math.min(50,limit),cursors,resource_types:selected,...(courses?{course_ids:courses}:{})}
      const {results} = await service.ctx.tools.execute({signal,calls:[{type:'tool-call',id:randomUUID(),name:'mcp__elearning__fetch',arguments:JSON.stringify(args)}]})
      signal.throwIfAborted()
      if (JSON.stringify(await verify(account_id,generation))!==JSON.stringify(allowed)) throw Error('课程范围已变化。')
      const result = results[0]?.result
      const page = result?.value?.structuredContent?.value ?? result?.value
      // Only fixed diagnostics can cross into briefing history. Service messages
      // and browser errors may contain account details or private course URLs.
      if (!result || result.isError) {
        let code
        try { code = JSON.parse(result?.error?.message)?.error_code } catch {}
        if (['login_required','login_timeout','login_form_error'].includes(code)) throw Error('学校登录未完成，请检查账号连接。')
        if (code==='network_timeout') throw Error('课程请求超时，请重试。')
        if (code==='read_failed') throw Error('课程内容解析失败。')
        throw Error('课程请求失败，请检查插件连接。')
      }
      if (!Array.isArray(page?.source_items)) throw Error('课程数据解析失败。')
      const items = page.source_items.map(row=>{
        if (row.account_id && row.account_id!==account_id || !selected.includes(row.payload?.resource_type) ||
            courses && !courses.includes(String(row.payload?.course_id))) throw Error('课程来源范围已变化。')
        return decorate(row,until,models)
      })
      return {...envelope,items,next_offset:page.next_offset,cursors:page.cursors,errors:page.errors ?? []}
    },
  }
}
