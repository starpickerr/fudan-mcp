import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { assertSingleCampusBundle, packageName, title } from '../plugin/src/identity.js'

const current = '@starpickerr/dsh-fudan-elearning'
const next = '@starpickerr/dsh-fudan'

test('the new display name retains the current npm channel and Cordis settings key', async () => {
  assert.equal(title, '复旦校园助手')
  assert.equal(packageName, current)
  const patch = await readFile(new URL('../plugin/cordis.patch.yml', import.meta.url), 'utf8')
  assert.match(patch, /id: alcor-elearning\s+name: '@starpickerr\/dsh-fudan-elearning'/)
})

test('only one campus bundle can own the profile, regardless of load order', () => {
  for (const active of [current, next]) {
    assert.doesNotThrow(() => assertSingleCampusBundle(['@deepseek-ai/dsh-base', active], active))
    for (const other of [current, next, '@alcor/elearning', '@stella/elearning']) {
      for (const order of [[active, other], [other, active]]) {
        assert.throws(() => assertSingleCampusBundle(order, active), /复旦校园助手/)
      }
    }
  }
  for (const bundles of [null, undefined, [], [next], ['@deepseek-ai/dsh-base']]) {
    assert.throws(() => assertSingleCampusBundle(bundles), /复旦校园助手/)
  }
})
