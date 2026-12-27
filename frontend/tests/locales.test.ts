import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, it } from 'node:test'
import en from '@/i18n/locales/en/ui'
import tr from '@/i18n/locales/tr/ui'
import zh from '@/i18n/locales/zh-CN/ui'

const src = join(process.cwd(), 'src')

function sourceText(folder: string): string {
  return readdirSync(folder, { withFileTypes: true }).map(entry => {
    const path = join(folder, entry.name)
    if (entry.isDirectory()) return entry.name === 'locales' ? '' : sourceText(path)
    return /\.(vue|ts)$/.test(entry.name) ? readFileSync(path, 'utf8') : ''
  }).join('\n')
}

const placeholders = (text: string) => [...new Set(text.match(/\{\w+\}/g) || [])].sort()

describe('interface texts', () => {
  const languages: Record<string, Record<string, string>> = { tr, en, zh }

  it('every text used in the code exists', () => {
    const used = new Set([...sourceText(src).matchAll(/['"`]ui\.(\w+)['"`]/g)].map(match => match[1]!))
    assert.ok(used.size > 300)
    assert.deepEqual([...used].filter(key => !(key in tr)), [])
  })

  it('all languages have the same texts with the same placeholders', () => {
    for (const [name, texts] of Object.entries(languages)) {
      assert.deepEqual(Object.keys(texts).sort(), Object.keys(tr).sort(), name)
      for (const [key, text] of Object.entries(texts)) {
        assert.deepEqual(placeholders(text), placeholders((tr as Record<string, string>)[key]!), `${name}.${key}`)
      }
    }
  })
})
