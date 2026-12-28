import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

const readJson = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'))

test('Windows executables and NSIS stay out of the shared mobile bundle', () => {
  const shared = readJson('../src-tauri/tauri.conf.json')
  assert.equal(shared.bundle.resources, undefined)
  assert.equal(shared.bundle.windows, undefined)
  assert.notDeepEqual(shared.bundle.targets, ['nsis'])
  const desktop = readJson('../src-tauri/tauri.windows.conf.json')
  assert.deepEqual(desktop.bundle.targets, ['nsis'])
  assert.ok(desktop.bundle.resources.includes('bin/yt-dlp.exe'))
  assert.ok(desktop.bundle.resources.includes('bin/ffmpeg.exe'))
})

test('Android permissions are platform scoped and register only the native mobile plugin', () => {
  const mobile = readJson('../src-tauri/capabilities/android.json')
  assert.deepEqual(mobile.platforms, ['android'])
  assert.ok(mobile.permissions.includes('mobile-download:default'))
  assert.ok(!mobile.permissions.includes('dialog:default'))
  const desktop = readJson('../src-tauri/capabilities/default.json')
  assert.ok(!desktop.platforms.includes('android'))
})

test('Rust mobile entry registers the Android engine without the Windows updater', () => {
  const code = readFileSync(new URL('../src-tauri/src/lib.rs', import.meta.url), 'utf8')
  assert.match(code, /cfg_attr\(mobile, tauri::mobile_entry_point\)/)
  assert.match(code, /tauri_plugin_mobile_download::init/)
  assert.match(code, /#\[cfg\(not\(target_os = "android"\)\)\]\s*mod updater/)
})

test('Android setup explicitly avoids the removed legacy tools package', () => {
  const workflow = readFileSync(new URL('../.github/workflows/android.yml', import.meta.url), 'utf8')
  assert.match(workflow, /uses: android-actions\/setup-android@v3\s+with:\s+packages: platform-tools/)
})

test('published Android builds use release while debug remains an explicit local command', () => {
  const pkg = readJson('../package.json')
  assert.equal(pkg.scripts['android:build'], 'tauri android build --apk --target aarch64 --ci')
  assert.equal(pkg.scripts['android:build:debug'], 'tauri android build --debug --apk --target aarch64 --ci')
})

test('generated Gradle host can invoke the conventional npm tauri entrypoint', () => {
  const pkg = readJson('../package.json')
  assert.equal(pkg.scripts.tauri, 'tauri')
})

test('ARM64 Android linker supports 16 KiB pages without changing Windows linking', () => {
  const build = readFileSync(new URL('../src-tauri/build.rs', import.meta.url), 'utf8')
  assert.match(build, /CARGO_CFG_TARGET_OS/)
  assert.match(build, /CARGO_CFG_TARGET_ARCH/)
  assert.match(build, /max-page-size=16384/)
  assert.match(build, /common-page-size=16384/)
})

test('Android requires a modern API and never bundles Windows runtimes', () => {
  const mobile = readJson('../src-tauri/tauri.android.conf.json')
  assert.ok(mobile.bundle.android.minSdkVersion >= 26)
  assert.deepEqual(mobile.bundle.resources, [])
})
