import { packageName, title } from './identity.js'
import {withModeView} from '../../../dsh-alcor-secretary/packages/dsh-alcor-plugin-information/src/mode-view.jsx'
import noticeStyle from '../../../dsh-alcor-secretary/packages/dsh-alcor-plugin-information/src/notice.css'
import React from 'react'
import { remote } from './remote.js'
import { SchoolConnection } from './connection-settings.jsx'
import style from '../../../dsh-alcor-secretary/packages/dsh-alcor-plugin-information/src/source-settings.css'
import connectionStyle from '../../../dsh-alcor-secretary/packages/dsh-alcor-plugin-information/src/connection-settings.css'

export const inject = ['configForms', 'slots', 'remote']
function Settings({ api, view, sharing }) {
  if (view === 'summary') return '连接复旦教务和 eLearning，查询课表、考试、成绩和作业。'
  if (globalThis.__ALCOR_SCHOOL_DEV__) return <section className="alcor-source-settings">
    <h2>{title}</h2><DevCourses sharing={sharing}/>
  </section>
  return <section className="alcor-source-settings"><h2>{title}</h2><SchoolConnection api={api} /></section>
}
export async function apply(ctx) {
  ctx.effect(() => { const element = document.createElement('style'); element.textContent = style + connectionStyle + noticeStyle; document.head.append(element); return () => element.remove() })
  await ctx.remote.$mount(remote)
  ctx.inject(['remote.alcorSchool'], inner => inner.slots.inject('plugins.bundle.config', () => inner.slots.register({ name: 'plugins.bundle.config', key: packageName, inject: () => ({ api: inner.remote.alcorSchool, sharing: globalThis.__ALCOR_DEV__ ? inner.remote.alcorSecretary : null }) }, withModeView(inner,'@alcor/elearning',Settings))))
}

// Optional Alcor integration. No access to another profile or its credentials.
function DevCourses({sharing}) {
  const [id,setId]=React.useState(null)
  const [result,setResult]=React.useState(null)
  const [busy,setBusy]=React.useState(false)
  React.useEffect(()=>{
    if(!sharing) return
    let live=true,checking=false
    async function poll() {
      if(checking) return
      checking=true
      try {
        const status=await sharing.laboratory({action:'shareStatus',service:'school'})
        if(live) setId(status.ok && status.value.state==='active'?status.value.id:null)
      } catch { if(live) setId(null) }
      finally { checking=false }
    }
    poll()
    const timer=setInterval(poll,2000)
    return ()=>{live=false;clearInterval(timer)}
  },[sharing])
  async function read() {
    setBusy(true)
    try {
      const res=await sharing.laboratory({action:'shareRun',service:'school',id})
      const current=await sharing.laboratory({action:'shareStatus',service:'school'})
      if(!res.ok || res.value.id!==id || !current.ok || current.value.id!==id) throw Error()
      setResult({id,rows:res.value.rows})
    } catch {setResult({id,error:true})}
    finally {setBusy(false)}
  }
  if(!id) return <p>模拟模式。请在正式版「开发授权」授权，再在开发版「开发环境」连接。无需填写密码。</p>
  return <>
    <p>真实操作模式 · 账号由正式版管理。作业操作请前往「开发环境」。</p>
    <button type="button" disabled={busy} onClick={read}>{busy?'读取中…':'读取已授权课程'}</button>
    {result?.id===id && (result.error?<p role="alert">无法读取课程，请检查授权。</p>:
      <ul>{result.rows.map((name,i)=><li key={i}>{name}</li>)}</ul>)}
  </>
}
