import assert from 'node:assert/strict'
import { test } from 'node:test'

test('Android host extracts bundled executables and configuration is idempotent', async () => {
  const { configureAndroidHost } = await import('../scripts/prepare-android.mjs')
  const input = 'plugins {}\nandroid {\n compileSdk = 37\n}\n'
  const result = configureAndroidHost(input)
  assert.match(result, /packaging\s*\{\s*jniLibs\s*\{\s*useLegacyPackaging = true/)
  assert.equal(configureAndroidHost(result), result)
})

test('Android host preparation fails closed on incompatible future templates', async () => {
  const { configureAndroidHost } = await import('../scripts/prepare-android.mjs')
  assert.throws(() => configureAndroidHost('plugins {}'), /android/)
  assert.throws(() => configureAndroidHost('android { packaging { jniLibs { useLegacyPackaging = false } } }'), /useLegacyPackaging/)
})
