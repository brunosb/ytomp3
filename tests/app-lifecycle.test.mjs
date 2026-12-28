import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import Module from 'node:module'
import { test } from 'node:test'
import { build } from 'esbuild'
import { createElement } from 'react'
import { act, create } from 'react-test-renderer'
import { createDownloadClient } from '../src/download-client.ts'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const result = await build({
  entryPoints: ['src/App.tsx'], bundle: true, platform: 'node', format: 'cjs', write: false,
  external: ['react', 'react-dom'], jsx: 'automatic', loader: { '.md': 'text', '.txt': 'text' },
  plugins: [{ name: 'lifecycle-ports', setup(builder) {
    builder.onLoad({ filter: /\/platform\.ts$/ }, () => ({
      contents: 'export const downloadClient = new Proxy({}, { get: (_, key) => globalThis.__lifecycleClient[key] })', loader: 'js',
    }))
    builder.onLoad({ filter: /\.jpg$/ }, () => ({ contents: 'export default "logo.jpg"', loader: 'js' }))
  } }],
})
const filename = new URL('./mounted-app.cjs', import.meta.url).pathname
const mod = new Module(filename)
mod.filename = filename
mod.paths = createRequire(import.meta.url).resolve.paths('react')
mod._compile(result.outputFiles[0].text, filename)

const active = { state: 'downloading', message: 'Serviço em execução', progress: 42 }
const done = { state: 'done', message: 'Concluído', progress: 100 }
const idle = { state: 'idle', message: 'Pronto', progress: null }
function deferred() {
  let resolve, reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}
async function mount(t, overrides = {}) {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const client = {
    mobile: true, getFolder: async () => 'content://downloads/Music',
    getStatus: async () => idle, chooseFolder: async () => null,
    download: async () => active, ...overrides,
  }
  globalThis.__lifecycleClient = client
  let renderer
  await act(async () => { renderer = create(createElement(mod.exports.App)) })
  t.after(async () => { await act(async () => renderer.unmount()); delete globalThis.__lifecycleClient })
  return { client, root: renderer.root, renderer }
}
const downloadButton = root => root.findByProps({ className: 'download' })
const pickerButtons = root => [root.findByProps({ 'aria-label': 'Configurar pasta' }), root.findByProps({ className: 'secondary' })]
const text = node => node.children.map(child => typeof child === 'string' ? child : text(child)).join('')
async function tick(t, ms) { await act(async () => { t.mock.timers.tick(ms) }) }

test('repeated query failures use capped backoff and only an authoritative terminal status unlocks controls', async t => {
  let queries = 0, recovered = false
  const terminal = { state: 'error', message: 'Falha informada pelo serviço', progress: null }
  const { root } = await mount(t, { getStatus: async () => {
    queries++
    if (recovered) return terminal
    if (queries === 1) return active
    throw new Error('IPC indisponível')
  } })
  await tick(t, 500)
  assert.equal(queries, 2)
  for (const delay of [1000, 2000, 4000, 8000, 8000]) {
    const before = queries
    await tick(t, delay - 1)
    assert.equal(queries, before)
    await tick(t, 1)
    assert.equal(queries, before + 1)
    assert.equal(downloadButton(root).props.disabled, true)
  }
  recovered = true
  await tick(t, 8000)
  assert.equal(downloadButton(root).props.disabled, false)
  assert.match(text(root.findByProps({ role: 'status' })), /Falha informada pelo serviço/)
  const before = queries
  await tick(t, 60000)
  assert.equal(queries, before, 'terminal status stops polling')
})

test('a slow status query cannot overlap with timers or repeated recovery clicks', async t => {
  let queries = 0
  const pending = deferred()
  const { root } = await mount(t, { getStatus: async () => {
    if (++queries === 1) return active
    if (queries === 2) throw new Error('IPC indisponível')
    return pending.promise
  } })
  await tick(t, 500)
  const retry = root.findAllByType('button').find(button => text(button) === 'VERIFICAR ESTADO')
  const reconcile = retry.props.onClick
  await act(async () => { reconcile(); reconcile() })
  await tick(t, 60000)
  assert.equal(queries, 3)
  assert.equal(downloadButton(root).props.disabled, true)
  await act(async () => { pending.resolve(done) })
  assert.equal(downloadButton(root).props.disabled, false)
})

test('unmount cancels scheduled retry work', async t => {
  let queries = 0
  const { renderer } = await mount(t, { getStatus: async () => {
    if (++queries === 1) return active
    throw new Error('IPC indisponível')
  } })
  await tick(t, 500)
  assert.equal(queries, 2)
  await act(async () => renderer.unmount())
  await tick(t, 60000)
  assert.equal(queries, 2)
})

test('a status reply arriving after unmount cannot restart polling', async t => {
  let queries = 0
  const pending = deferred()
  const { renderer } = await mount(t, { getStatus: async () => {
    return ++queries === 1 ? active : pending.promise
  } })
  await tick(t, 500)
  await act(async () => renderer.unmount())
  await act(async () => { pending.resolve(active) })
  await tick(t, 60000)
  assert.equal(queries, 2)
})

test('desktop retains awaited completion and error behavior without Android polling', async t => {
  let queries = 0, starts = 0
  const { root } = await mount(t, {
    mobile: false,
    getStatus: async () => { queries++; return idle },
    download: async () => {
      if (++starts === 1) return done
      throw new Error('Falha desktop')
    },
  })
  const enter = async () => act(async () => { root.findByProps({ id: 'video-url' }).props.onChange({ target: { value: 'https://youtu.be/example' } }) })
  await enter()
  await act(async () => { await downloadButton(root).props.onClick() })
  assert.equal(downloadButton(root).props.disabled, false)
  assert.equal(root.findByProps({ id: 'video-url' }).props.value, '')
  assert.match(text(root.findByProps({ role: 'status' })), /Concluído/)
  await enter()
  await act(async () => { await downloadButton(root).props.onClick() })
  assert.equal(downloadButton(root).props.disabled, false)
  assert.match(text(root.findByProps({ role: 'status' })), /Falha desktop/)
  await tick(t, 60000)
  assert.equal(queries, 1)
})

test('mounted desktop App displays the real client native success warning without polling', async t => {
  const pending = deferred()
  const warning = 'Tudo pronto! O MP3 foi salvo. Aviso offline: atualização indisponível; versão instalada utilizada.'
  const failure = new Error('Falha desktop. Aviso offline: atualização indisponível.')
  const calls = []
  let starts = 0
  const client = createDownloadClient('desktop', {
    invoke: async (command, args) => {
      calls.push([command, args])
      if (command === 'get_download_folder') return '/Music'
      assert.equal(command, 'download_mp3', 'desktop must not call Android status polling')
      if (++starts === 1) return pending.promise
      throw failure
    },
    chooseDesktopFolder: async () => null,
  })
  const { root } = await mount(t, client)
  const enter = async () => act(async () => { root.findByProps({ id: 'video-url' }).props.onChange({ target: { value: 'https://youtu.be/owned' } }) })
  await enter()
  let completion
  await act(async () => { completion = downloadButton(root).props.onClick() })
  assert.equal(downloadButton(root).props.disabled, true)
  assert.doesNotMatch(text(root.findByProps({ role: 'status' })), /Aviso offline/)
  await act(async () => { pending.resolve(warning); await completion })
  assert.equal(text(root.findByProps({ role: 'status' })), warning)
  assert.equal(downloadButton(root).props.disabled, false)
  assert.equal(root.findByProps({ id: 'video-url' }).props.value, '')
  await enter()
  await act(async () => { await downloadButton(root).props.onClick() })
  assert.equal(text(root.findByProps({ role: 'status' })), String(failure))
  assert.equal(downloadButton(root).props.disabled, false)
  await tick(t, 60000)
  assert.deepEqual(calls, [
    ['get_download_folder', undefined],
    ['download_mp3', { url: 'https://youtu.be/owned', outputDir: '/Music' }],
    ['download_mp3', { url: 'https://youtu.be/owned', outputDir: '/Music' }],
  ])
})

test('lost native start acknowledgement reconciles the service rather than assuming it stopped', async t => {
  let queries = 0
  const { root } = await mount(t, {
    getStatus: async () => ++queries === 1 ? idle : active,
    download: async () => { throw new Error('Resposta IPC perdida') },
  })
  await act(async () => { root.findByProps({ id: 'video-url' }).props.onChange({ target: { value: 'https://youtu.be/example' } }) })
  await act(async () => { await downloadButton(root).props.onClick() })
  assert.equal(downloadButton(root).props.disabled, true, 'the service may have started despite the rejected IPC response')
  for (const button of pickerButtons(root)) assert.equal(button.props.disabled, true)
  await tick(t, 500)
  assert.equal(queries, 2)
  assert.match(text(root.findByProps({ role: 'status' })), /Serviço em execução/)
})

test('pending native start keeps controls locked and does not poll a premature idle status', async t => {
  const started = deferred()
  let queries = 0, starts = 0, picks = 0
  const { root } = await mount(t, {
    getStatus: async () => { queries++; return idle },
    download: () => { starts++; return started.promise },
    chooseFolder: async () => { picks++; return null },
  })
  await act(async () => { root.findByProps({ id: 'video-url' }).props.onChange({ target: { value: 'https://youtu.be/example' } }) })
  const start = downloadButton(root).props.onClick
  const pick = pickerButtons(root)[0].props.onClick
  await act(async () => { start(); start(); pick() })
  assert.equal(starts, 1)
  assert.equal(picks, 0, 'stale picker handlers cannot race a new download')
  await tick(t, 1000)
  assert.equal(queries, 1, 'do not reconcile before the start request has settled')
  assert.equal(downloadButton(root).props.disabled, true)
  await act(async () => { started.resolve(active) })
  assert.equal(downloadButton(root).props.disabled, true)
})

test('folder picker rejection reports its own error and releases the picker guard', async t => {
  let picks = 0
  const { root } = await mount(t, { chooseFolder: async () => {
    if (++picks === 1) throw new Error('Picker indisponível')
    return null
  } })
  await act(async () => { await pickerButtons(root)[0].props.onClick() })
  const alert = root.findAllByProps({ role: 'alert' }).find(node => /Picker indisponível/.test(text(node)))
  assert.ok(alert, 'folder errors must be visible without overwriting service status')
  assert.equal(downloadButton(root).props.disabled, false)
  await act(async () => { await pickerButtons(root)[1].props.onClick() })
  assert.equal(picks, 2)
  for (const button of pickerButtons(root)) assert.equal(button.props.disabled, false)
})

test('pending folder picker disables both entries and synchronously rejects overlapping picker/download calls', async t => {
  const picked = deferred()
  let picks = 0, downloads = 0
  const { root } = await mount(t, {
    chooseFolder: () => { picks++; return picked.promise },
    download: async () => { downloads++; return active },
  })
  await act(async () => { root.findByProps({ id: 'video-url' }).props.onChange({ target: { value: 'https://youtu.be/example' } }) })
  const [settings, change] = pickerButtons(root)
  const start = downloadButton(root).props.onClick
  await act(async () => { settings.props.onClick(); change.props.onClick(); start() })
  assert.equal(picks, 1, 'two same-turn clicks must open only one native picker')
  assert.equal(downloads, 0, 'a stale download handler must not race the picker')
  for (const button of pickerButtons(root)) assert.equal(button.props.disabled, true)
  assert.equal(downloadButton(root).props.disabled, true)
  await act(async () => { picked.resolve('content://downloads/New') })
  for (const button of pickerButtons(root)) assert.equal(button.props.disabled, false)
  assert.equal(downloadButton(root).props.disabled, false)
  assert.equal(root.findByProps({ className: 'folder-path' }).props.title, 'content://downloads/New')
})

test('explicit recovery reconciles a disconnected active service without unlocking before the reply', async t => {
  let queries = 0
  const recovered = deferred()
  const { root } = await mount(t, { getStatus: async () => {
    if (++queries === 1) return active
    if (queries === 2) throw new Error('IPC indisponível')
    return recovered.promise
  } })
  await tick(t, 500)
  const retry = root.findAllByType('button').find(button => text(button) === 'VERIFICAR ESTADO')
  assert.ok(retry, 'query failures need an explicit reconciliation action')
  await act(async () => { retry.props.onClick() })
  assert.equal(queries, 3, 'recovery must bypass the retry delay')
  assert.equal(downloadButton(root).props.disabled, true)
  assert.equal(retry.props.disabled, true)
  await act(async () => { recovered.resolve(done) })
  assert.equal(downloadButton(root).props.disabled, false)
  assert.equal(root.findAllByProps({ role: 'alert' }).length, 0)
})

test('initial status query failure stays unknown and locked until a successful retry', async t => {
  let queries = 0
  const { root } = await mount(t, { getStatus: async () => {
    if (++queries === 1) throw new Error('IPC inicial indisponível')
    return idle
  } })
  assert.equal(downloadButton(root).props.disabled, true, 'a failed initial query is not proof the service is idle')
  for (const button of pickerButtons(root)) assert.equal(button.props.disabled, true)
  await tick(t, 1000)
  assert.equal(queries, 2)
  assert.equal(downloadButton(root).props.disabled, false)
})

test('initial folder failure does not discard independently recovered active status', async t => {
  const folder = deferred()
  const { root } = await mount(t, { getFolder: () => folder.promise, getStatus: async () => active })
  await act(async () => { folder.reject(new Error('Pasta indisponível')) })
  assert.equal(downloadButton(root).props.disabled, true, 'folder failure must not unlock a running service')
  assert.match(text(root.findByProps({ role: 'status' })), /Serviço em execução/)
})

test('temporary status IPC failure preserves active service lock and retries to completion', async t => {
  let queries = 0
  const { root } = await mount(t, { getStatus: async () => {
    queries++
    if (queries === 2) throw new Error('IPC indisponível')
    return queries === 1 ? active : done
  } })
  assert.equal(downloadButton(root).props.disabled, true)
  await tick(t, 1000)
  assert.equal(downloadButton(root).props.disabled, true, 'IPC failure must not unlock a running service')
  for (const button of pickerButtons(root)) assert.equal(button.props.disabled, true)
  assert.match(text(root.findByProps({ role: 'status' })), /Serviço em execução/)
  await tick(t, 1000)
  assert.equal(queries, 3, 'status polling must recover without a remount')
  assert.equal(downloadButton(root).props.disabled, false)
  assert.match(text(root.findByProps({ role: 'status' })), /Concluído/)
})
