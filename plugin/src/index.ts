import { assertSingleCampusBundle } from './identity.js'
import {modeConfig,guardSource} from '../../../dsh-alcor-secretary/packages/dsh-alcor-plugin-information/src/host-policy.js'
import { registerBundledSkills } from '../../../dsh-alcor-secretary/packages/dsh-alcor-organizer/src/skills.js'
import { join } from 'node:path'
import { Service } from '@deepseek-ai/cordis'
import { Remote, TypertRemoteService } from '@deepseek-ai/dsh-typert-protocol'
import { dshHomePath } from '@deepseek-ai/dsh-home-paths'
import { schoolMode } from './dev-school.js'
import Elearning, { checkConnection } from './elearning.js'
import { remote, schemas } from './remote.js'
import { initializeProfile } from '../../../dsh-alcor-secretary/packages/dsh-alcor-organizer/src/profile-migration.js'

class SchoolRemote extends TypertRemoteService {
  static inject = ['typert', 'alcorElearning']
  constructor(ctx) { super(ctx, 'alcorSchool', { namespace: 'alcorSchool' }) }
  async [Service.init]() { this.ctx.typert.register({ package: '@alcor/elearning', face: 'host', schemas: [], invocations: remote.descriptors, model: { services: [], events: [], objects: [] } }) }
  private checkOwner() {
    const call = this.ctx.invocation
    if (call?.peer?.principal?.kind !== 'owner' || call.signal.aborted || call.peer.signal.aborted) throw new Error('请在本机的复旦校园助手设置中管理学校账号。')
  }
  @Remote elearningAccount(request) { this.checkOwner(); schemas.elearningAccount[0].parse(request); return this.ctx.alcorElearning.state({ includeUsername: true }) }
  @Remote saveElearningAccount(request) { this.checkOwner(); return this.ctx.alcorElearning.save(schemas.saveElearningAccount[0].parse(request)) }
  @Remote removeElearningAccount(request) { this.checkOwner(); schemas.removeElearningAccount[0].parse(request); return this.ctx.alcorElearning.remove() }
  @Remote setAcademicAccess(request) { this.checkOwner(); return this.ctx.alcorElearning.setAcademicAccess(schemas.setAcademicAccess[0].parse(request)) }
  @Remote checkElearning(request) { this.checkOwner(); schemas.checkElearning[0].parse(request); return checkConnection(this.ctx) }
}

export const inject = ['credentials', 'authorization', 'tools', 'typert']
export const Config=modeConfig('both')
export async function apply(ctx, config) {
  assertSingleCampusBundle(ctx.get('profileContext')?.startedBundles)
  await initializeProfile(ctx)
  const profile = ctx.get('profileContext')?.dir ?? dshHomePath('profiles', 'default')
  registerBundledSkills(ctx, 'alcor-elearning', new URL('../skills/', import.meta.url))
  if (schoolMode()!=='daily') ctx.on('webserver/index-inject',rows=>rows.push({kind:'global',name:'__ALCOR_SCHOOL_DEV__',value:true}))
  guardSource(ctx,config,'mcp__elearning__')
  if (schoolMode() !== 'daily' && ctx.get('alcorElearning')) throw Error('Dev 不复用外部学校连接。')
  if (ctx.get('alcorElearning')) ctx.logger.warn('沿用已有的学校连接；如需使用随包服务，请停用旧配置后重启。')
  else await ctx.plugin(Elearning, { profile, dataDir: join(profile, 'alcor', 'elearning') }).await()
  await ctx.plugin(SchoolRemote).await()
}
