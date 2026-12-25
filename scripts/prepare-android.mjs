import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const marker = '// YToMP3: extracted executable Android runtimes.'

export function configureAndroidHost(source) {
  if (/useLegacyPackaging\s*=\s*false/.test(source)) {
    throw new Error('Conflicting useLegacyPackaging setting in generated Android host.')
  }
  if (source.includes(marker)) {
    if (!/useLegacyPackaging\s*=\s*true/.test(source)) throw new Error('Android runtime packaging marker is inconsistent.')
    return source
  }
  if (!/\bandroid\s*\{/.test(source)) throw new Error('Generated android block was not found; review the Tauri template.')
  return source.replace(/\bandroid\s*\{/, match => `${match}\n    ${marker}\n    packaging { jniLibs { useLegacyPackaging = true } }\n`)
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const file = fileURLToPath(new URL('../src-tauri/gen/android/app/build.gradle.kts', import.meta.url))
  const original = readFileSync(file, 'utf8')
  const configured = configureAndroidHost(original)
  if (configured !== original) writeFileSync(file, configured)
  console.log('Android executable-runtime packaging configured.')
}
