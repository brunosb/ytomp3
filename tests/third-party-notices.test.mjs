import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import Module from 'node:module'
import { test } from 'node:test'
import { build } from 'esbuild'
import { renderToStaticMarkup } from 'react-dom/server'
import { createElement } from 'react'

test('Android component notices and license texts are readable without network access', async () => {
  const result = await build({
    entryPoints: ['src/ThirdPartyNotices.tsx'], bundle: true, platform: 'node', format: 'cjs', write: false,
    external: ['react', 'react-dom'], jsx: 'automatic', loader: { '.md': 'text', '.txt': 'text' }, logLevel: 'silent',
  })
  const filename = new URL('./notices-render.cjs', import.meta.url).pathname
  const mod = new Module(filename)
  mod.filename = filename
  mod.paths = createRequire(import.meta.url).resolve.paths('react')
  mod._compile(result.outputFiles[0].text, filename)
  const html = renderToStaticMarkup(createElement(mod.exports.ThirdPartyNotices))
  assert.match(html, /Licenças dos componentes/)
  assert.match(html, /youtubedl-android/)
  assert.match(html, /GNU GENERAL PUBLIC LICENSE/)
  assert.match(html, /Python Software Foundation/)
  assert.doesNotMatch(html, /<iframe/)
})
