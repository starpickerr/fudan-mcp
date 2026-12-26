import assert from 'node:assert/strict'
import test from 'node:test'
import {briefingProvider} from '../plugin/src/briefing-provider.js'
const service = {generation:1,briefingSource:async()=>({accountId:'A',arguments:{course_ids:['2']}}),
  courseOptions:async()=>[{id:'2',name:'Course'},{id:'3',name:'Not authorized'}]}
const args = {source_id:'courses',account_id:'A',offset:0,limit:100,until:'2026-11-12T09:00:00Z',filters:{resource_types:['grade']}}
const signal = AbortSignal.timeout(20000)
test('directory defaults, scope enforcement and zero grade',async()=>{
  const provider = briefingProvider({...service,ctx:{tools:{execute:async({calls:[call]})=>{
    const options=JSON.parse(call.arguments)
    assert.equal(options.limit,50)
    assert.deepEqual(options.course_ids,['2'])
    assert.deepEqual(options.resource_types,['grade'])
    return {results:[{result:{value:{next_offset:null,source_items:[{source_id:'2:grade:1',payload:{course_id:'2',resource_type:'grade',submission_status:'graded',score:0}}]}}}]}
  }}}})
  const {sources:[row]} = await provider.sources({legacy_policy:{course_grade:'exclude'}})
  assert.deepEqual(row.defaults.course_ids,['2'])
  assert.equal(row.defaults.resource_types.includes('course_grade'),false)
  assert.deepEqual(row.filters[0].options,[])
  const {sources:[expanded]} = await provider.sources({include_options:true,account_id:'A'})
  assert.equal(expanded.filters[0].options.length,1)
  await assert.rejects(provider.fetch({...args,filters:{course_ids:['3']}},signal),/范围/)
  await assert.rejects(provider.fetch({...args,account_id:'B'},signal),/账号/)
  const page=await provider.fetch(args,signal)
  assert.match(page.items[0].payload.briefing_decision.summary,/0/)
  assert.equal(page.items[0].payload.entity_id,'2:assignment:1')
})
test('revocation during page read cannot yield any items', async()=>{
  const active = {...service,ctx:{tools:{execute:async()=>{
    active.generation++
    return {results:[{result:{value:{next_offset:null,source_items:[]}}}]}
  }}}}
  await assert.rejects(briefingProvider(active).fetch(args,signal),/连接已变化/)
})
test('a correction shows both visible grades including zero',async()=>{
  const payload={course_id:'2',resource_type:'grade',submission_status:'graded',score:85,points_possible:100,
    previous_grade:{score:0,points_possible:100}}
  const provider=briefingProvider({...service,ctx:{tools:{execute:async()=>({
    results:[{result:{value:{next_offset:null,source_items:[{source_id:'2:grade:1',payload}]}}}]
  })}}})
  const page=await provider.fetch(args,signal)
  assert.equal(page.items[0].payload.briefing_decision.summary,'改分：0 / 100 → 85 / 100')
})

test('deadline change is visible, closed items are never actionable',async()=>{
  const items=['待提交','已关闭','可补交'].map((availability,i)=>({
    source_id:'2:assignment:'+i,payload:{course_id:'2',resource_type:'assignment',submission_status:'unsubmitted',
      body:'完整说明',availability,previous_due_at:'2026-11-11T00:00:00Z',
      due_at:i===2?'2026-11-11T12:00:00Z':'2026-11-15T00:00:00Z'}
  }))
  const provider=briefingProvider({...service,ctx:{tools:{execute:async()=>({
    results:[{result:{value:{next_offset:null,source_items:items}}}]
  })}}})
  const page=await provider.fetch({...args,filters:{resource_types:['assignment']}},signal)
  const decisions=page.items.map(x=>x.payload.briefing_decision)
  assert.match(decisions[0].summary,/变更.*→/)
  assert.equal(decisions[1].selected,false)
  assert.match(decisions[2].summary,/可补交/)
})

test('agent course list keeps student-visible status and dates without sending every body', async()=>{
  const {summarizeCoursePage}=await import('../plugin/src/elearning-list.js')
  const payload={item_type:'quiz',item_id:'3',grading_status:'已评分',score:0,submission_label:'迟交',
    due_at:'2026-11-14T00:00:00Z',lock_at:'2026-11-15T00:00:00Z',body:'不要传送完整列表正文'}
  const page={source_items:[{source_id:'2:grade:3',payload}],next_offset:1}
  const result=await summarizeCoursePage({name:'mcp__elearning__fetch',agent:'test',arguments:{view:'grades'}},
    {value:{structuredContent:{value:page}}},async()=>({kind:'accept'}))
  const {value}=JSON.parse(result.content[0].text)
  const item=value.source_items[0]
  assert.equal(value.next_offset,1)
  assert.equal(item.score,0)
  assert.equal(item.item_type,'quiz')
  assert.equal(item.grading_status,'已评分')
  assert.equal(item.submission_label,'迟交')
  assert.equal(item.lock_at,payload.lock_at)
  assert(!Object.hasOwn(item,'body'))
})

test('provider preserves failure stages without forwarding raw login or network details', async()=>{
  const secret='https://example.invalid/?password=private'
  const result={isError:true,error:{}}
  const provider=briefingProvider({...service,ctx:{tools:{execute:async()=>({results:[{result}]})}}})
  for(const [error_code,reason] of [['login_required',/登录/],['login_timeout',/登录/],['network_timeout',/超时/],
    ['school_http_error',/请求/],['read_failed',/解析/],[secret,/请求/]]){
    result.error.message=JSON.stringify({error_code,message:secret})
    await assert.rejects(provider.fetch(args,signal),error=>{
      assert.match(error.message,reason)
      assert.equal(error.message.includes(secret),false)
      return true
    })
  }
  result.isError=false
  result.value={source_items:'not a list'}
  await assert.rejects(provider.fetch(args,signal),/解析/)
})
