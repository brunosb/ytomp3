import assert from 'node:assert/strict'
import { test } from 'node:test'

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
