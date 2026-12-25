import assert from 'node:assert/strict'
import { test } from 'node:test'

const { createDownloadClient } = await import('../src/download-client.ts')

function makeClient(platform, responses = {}) {
  const calls = []
  const client = createDownloadClient(platform, {
    invoke: async (command, args) => {
      calls.push([command, args])
      return responses[command]
    },
    chooseDesktopFolder: async () => responses.folder ?? null,
  })
  return { client, calls }
}

test('Android returns downloading rather than falsely announcing MP3 completion', async () => {
  const { client, calls } = makeClient('android', { 'plugin:mobile-download|download_mp3': 'job-1' })
  const status = await client.download(' https://youtu.be/owned-video ', 'content://provider/tree/Music')
  assert.equal(status.state, 'downloading')
  assert.deepEqual(calls, [['plugin:mobile-download|download_mp3', {
    url: 'https://youtu.be/owned-video', outputDir: 'content://provider/tree/Music',
  }]])
})

test('desktop keeps its original commands and waits for conversion to finish', async () => {
  const { client, calls } = makeClient('desktop', { folder: '/home/bruno/Music', get_download_folder: '/home/bruno/Downloads' })
  assert.equal(await client.getFolder(), '/home/bruno/Downloads')
  assert.equal(await client.chooseFolder(), '/home/bruno/Music')
  assert.equal((await client.download('https://www.youtube.com/watch?v=owned', '/home/bruno/Music')).state, 'done')
  assert.deepEqual(calls, [
    ['get_download_folder', undefined],
    ['set_download_folder', { path: '/home/bruno/Music' }],
    ['download_mp3', { url: 'https://www.youtube.com/watch?v=owned', outputDir: '/home/bruno/Music' }],
  ])
})

test('cancelled desktop folder selection leaves settings unchanged', async () => {
  const { client, calls } = makeClient('desktop')
  assert.equal(await client.chooseFolder(), null)
  assert.deepEqual(calls, [])
})

test('Android recovers the active service status and its saved destination', async () => {
  const status = { state: 'downloading', message: 'Convertendo...', progress: null }
  const { client, calls } = makeClient('android', {
    'plugin:mobile-download|get_download_folder': 'content://provider/tree/Music',
    'plugin:mobile-download|get_download_status': status,
  })
  assert.equal(await client.getFolder(), 'content://provider/tree/Music')
  assert.deepEqual(await client.getStatus(), status)
  assert.deepEqual(calls, [
    ['plugin:mobile-download|get_download_folder', undefined],
    ['plugin:mobile-download|get_download_status', undefined],
  ])
})

test('mobile folder labels tolerate malformed percent escapes and preserve desktop paths', async () => {
  const { folderDisplayName } = await import('../src/download-client.ts')
  assert.equal(folderDisplayName('content://provider/tree/primary%3AMusic', true), 'primary:Music')
  assert.equal(folderDisplayName('content://provider/tree/Music%', true), 'Music%')
  assert.equal(folderDisplayName('C:\\Users\\Bruno\\Music', false), 'C:\\Users\\Bruno\\Music')
})

test('invalid native status is reported instead of leaving the UI indefinitely busy', async () => {
  const { client } = makeClient('android', { 'plugin:mobile-download|get_download_status': { state: 'unknown' } })
  await assert.rejects(() => client.getStatus(), /estado/)
})

test('unsafe URLs never reach either native engine', async () => {
  for (const platform of ['android', 'desktop']) {
    for (const url of ['file:///etc/passwd', 'https://youtube.com.evil.test/x', 'https://example.com', 'https://user:pass@youtube.com/x', 'https://youtube.com:8443/x', 'not a url']) {
      const { client, calls } = makeClient(platform)
      await assert.rejects(() => client.download(url, 'destination'), /YouTube/)
      assert.deepEqual(calls, [])
    }
  }
})

test('missing folder is rejected without starting work', async () => {
  const { client, calls } = makeClient('android')
  await assert.rejects(() => client.download('https://youtu.be/owned', ''), /pasta/)
  assert.deepEqual(calls, [])
})

test('Android selects a persisted SAF folder through the native plugin', async () => {
  const { createDownloadClient } = await import('../src/download-client.ts')
  const calls = []
  const client = createDownloadClient('android', {
    invoke: async (command, args) => {
      calls.push([command, args])
      return 'content://provider/tree/Music'
    },
    chooseDesktopFolder: async () => { throw new Error('Desktop picker used on Android') },
  })
  assert.equal(await client.chooseFolder(), 'content://provider/tree/Music')
  assert.deepEqual(calls, [['plugin:mobile-download|choose_download_folder', undefined]])
})
