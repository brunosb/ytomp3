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

test('Android host extracts bundled executables and configuration is idempotent', async () => {
  const { configureAndroidHost } = await import('../scripts/prepare-android.mjs')
  const input = 'plugins {}\nandroid {\n compileSdk = 37\n}\n'
  const result = configureAndroidHost(input)
  assert.match(result, /packaging\s*\{\s*jniLibs\s*\{\s*useLegacyPackaging = true/)
  assert.match(result, /storeType = "PKCS12"/)
  assert.match(result, /signingConfig = signingConfigs.getByName\("ytomp3Release"\)/)
  assert.match(result, /isDebuggable = false/)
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
