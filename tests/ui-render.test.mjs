import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import Module from 'node:module'
import { test } from 'node:test'
import { build } from 'esbuild'
import { renderToStaticMarkup } from 'react-dom/server'
import { createElement } from 'react'

const result = await build({
  entryPoints: ['src/App.tsx'], bundle: true, platform: 'node', format: 'cjs', write: false,
  external: ['react', 'react-dom'], jsx: 'automatic', loader: { '.md': 'text', '.txt': 'text' },
  plugins: [{ name: 'test-image', setup(builder) {
    builder.onLoad({ filter: /\.jpg$/ }, () => ({ contents: 'export default "logo.jpg"', loader: 'js' }))
  } }],
})
const filename = new URL('./rendered-app.cjs', import.meta.url).pathname
const mod = new Module(filename)
mod.filename = filename
mod.paths = createRequire(import.meta.url).resolve.paths('react')
mod._compile(result.outputFiles[0].text, filename)

test('shared UI has mobile URL entry, accessible status and correctly associated label', () => {
  const html = renderToStaticMarkup(createElement(mod.exports.App))
  assert.match(html, /type="url"/)
  assert.match(html, /for="video-url"/)
  assert.match(html, /id="video-url"/)
  assert.match(html, /role="status"/)
  assert.match(html, /aria-live="polite"/)
})
