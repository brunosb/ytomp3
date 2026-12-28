import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

test('Android CI retains only public verification diagnostics independently of release approval', () => {
  const workflow = readFileSync(new URL('../.github/workflows/android.yml', import.meta.url), 'utf8')
  assert.match(workflow, /--diagnostics android-diagnostics\/public-verification\.json/)
  assert.match(workflow, /- uses: actions\/upload-artifact@v4\n        if: always\(\)\n        with:\n          name: Android-public-verification-diagnostics\n          path: android-diagnostics\/public-verification\.json/)
  const diagnosticUpload = workflow.split('name: Android-public-verification-diagnostics')[1]?.split('      - ')[0]
  assert.doesNotMatch(diagnosticUpload ?? '', /\.apk|verified-android|keystore|signing-\*/)
})

test('post-R8 ZIP constructor acceptance checks the exact verified APK before any release upload', () => {
  const workflow = readFileSync(new URL('../.github/workflows/android.yml', import.meta.url), 'utf8')
  const android = workflow.split(/^  android:\n/m)[1].split(/^  windows-regression:\n/m)[0]
  const steps = android.split(/^      - /m).slice(1)
  const build = steps.findIndex(step => step.includes('scripts/build-android-release.py'))
  const junit = steps.findIndex(step => step.includes(':tauri-plugin-mobile-download:testDebugUnitTest'))
  const signature = steps.findIndex(step => step.includes('scripts/verify-android-release.py'))
  const gate = steps.findIndex(step => step.includes('scripts/verify-zip-extra-field-constructors.py'))
  const upload = steps.findIndex(step => step.includes('name: YToMP3-Android-ARM64-release'))
  assert.ok(gate > build && gate > junit && gate > signature && gate < upload)
  assert.match(steps[gate], /id: zip-extra-fields/)
  assert.match(steps[gate], /--apk verified-android\/YToMP3-Android-arm64\.apk/)
  assert.match(steps[gate], /--mapping src-tauri\/gen\/android\/app\/build\/outputs\/mapping\s*$/)
  assert.doesNotMatch(steps[gate], /if:|continue-on-error|\|\| true|testDebug/)
  assert.match(steps[upload], /if: success\(\) && steps\.zip-extra-fields\.outcome == 'success'/)
  assert.match(steps[upload], /path: verified-android\/\*/)
  const evidence = steps.find(step => step.includes('name: Android-build-evidence'))
  assert.match(evidence, /if: always\(\)/)
  const mappingPrefix = 'src-tauri/gen/android/app/build/outputs/mapping/'
  const mappingReports = evidence.split('\n').map(line => line.trim()).filter(line => line.startsWith(mappingPrefix))
  assert.deepEqual(mappingReports, ['mapping.txt', 'seeds.txt', 'configuration.txt', 'usage.txt']
    .map(file => mappingPrefix + '**/' + file))
  assert.doesNotMatch(evidence, /\.apk|keystore|\.log|env/)
  const evidencePaths = evidence.split('path: |\n')[1].split('          retention-days:')[0]
    .trim().split('\n').map(line => line.trim())
  assert.deepEqual(evidencePaths, ['src-tauri/Cargo.lock',
    'src-tauri/gen/android/**/build/test-results/**/*.xml',
    'src-tauri/plugins/**/build/test-results/**/*.xml', ...mappingReports])
})

test('Android host extracts bundled executables and configuration is idempotent', async () => {
  const { configureAndroidHost } = await import('../scripts/prepare-android.mjs')
  const input = 'plugins {}\nandroid {\n compileSdk = 37\n buildTypes { getByName("release") { isMinifyEnabled = true } }\n}\n'
  const result = configureAndroidHost(input)
  assert.match(result, /packaging\s*\{\s*jniLibs\s*\{\s*useLegacyPackaging = true/)
  assert.match(result, /storeType = "PKCS12"/)
  assert.match(result, /signingConfig = signingConfigs.getByName\("ytomp3Release"\)/)
  assert.match(result, /isDebuggable = false/)
  assert.match(result, /isMinifyEnabled = true/)
  assert.match(result, /ANDROID_KEYSTORE_PATH/)
  assert.match(result, /ANDROID_KEYSTORE_PASSWORD/)
  assert.match(result, /ANDROID_KEY_ALIAS/)
  assert.match(result, /ANDROID_KEY_PASSWORD/)
  assert.match(result, /gradle.taskGraph.whenReady/)
  assert.equal(configureAndroidHost(result), result)
})

test('Android host preparation fails closed on incompatible future templates', async () => {
  const { configureAndroidHost } = await import('../scripts/prepare-android.mjs')
  assert.throws(() => configureAndroidHost('plugins {}'), /android/)
  assert.throws(() => configureAndroidHost('android { signingConfigs { create("other") {} } }'), /signing/)
  const configured = configureAndroidHost('android {}')
  assert.throws(() => configureAndroidHost(configured.replace('storeType = "PKCS12"', 'storeType = "JKS"')), /signing/)
  assert.throws(() => configureAndroidHost(configured.replace('isDebuggable = false', 'isDebuggable = true')), /signing/)
  assert.throws(() => configureAndroidHost('android { packaging { jniLibs { useLegacyPackaging = false } } }'), /useLegacyPackaging/)
})
