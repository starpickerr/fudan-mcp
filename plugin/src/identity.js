import manifest from '../package.json' with { type: 'json' }
import zh from '../locale/zh.json' with { type: 'json' }

export const packageName = manifest.name
export const title = zh.meta.title

// A disabled package may remain installed for rollback. Only active bundles compete.
const campusBundles = new Set([
  '@starpickerr/dsh-fudan-elearning', '@starpickerr/dsh-fudan',
  '@alcor/elearning', '@stella/elearning',
])

export function assertSingleCampusBundle(startedBundles, owner = packageName) {
  const active = Array.isArray(startedBundles) && startedBundles.filter(name => campusBundles.has(name))
  if (!active || !active.includes(owner)) {
    throw new Error(`无法确认当前 Profile 中的${title}插件，已停止启动。`)
  }
  if (active.length !== 1) {
    throw new Error(`${title}只能启用一个版本。请在此 Profile 停用重复的插件后重启。`)
  }
}
