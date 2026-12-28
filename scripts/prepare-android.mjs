import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const marker = '// YToMP3: extracted executable Android runtimes.'
const signingMarker = '// YToMP3: environment-only PKCS12 release signing.'
const signingBlock = `
${signingMarker}
val ytomp3SigningNames = listOf("ANDROID_KEYSTORE_PATH", "ANDROID_KEYSTORE_PASSWORD", "ANDROID_KEY_ALIAS", "ANDROID_KEY_PASSWORD")
val ytomp3Signing = ytomp3SigningNames.associateWith { System.getenv(it)?.takeIf { value -> value.isNotBlank() } }
val ytomp3HasSigning = ytomp3Signing.values.all { it != null }
if (ytomp3Signing.values.any { it != null } && !ytomp3HasSigning) {
    throw GradleException("Incomplete Android release signing environment.")
}
// Debug development and Kotlin test tasks need no release key. Release tasks do.
gradle.taskGraph.whenReady {
    if (allTasks.any { it.project == project && it.name.contains("release", ignoreCase = true) } && !ytomp3HasSigning) {
        throw GradleException("Android release signing environment is required; unsigned release builds are forbidden.")
    }
}
android {
    signingConfigs {
        if (ytomp3HasSigning) {
            create("ytomp3Release") {
                storeFile = file(ytomp3Signing.getValue("ANDROID_KEYSTORE_PATH")!!)
                storePassword = ytomp3Signing.getValue("ANDROID_KEYSTORE_PASSWORD")!!
                keyAlias = ytomp3Signing.getValue("ANDROID_KEY_ALIAS")!!
                keyPassword = ytomp3Signing.getValue("ANDROID_KEY_PASSWORD")!!
                storeType = "PKCS12"
            }
        }
    }
    buildTypes.getByName("release") {
        isDebuggable = false
        isJniDebuggable = false
        if (ytomp3HasSigning) {
            signingConfig = signingConfigs.getByName("ytomp3Release")
        }
    }
}
// YToMP3: end release signing.
`

export function configureAndroidHost(source) {
  if (/useLegacyPackaging\s*=\s*false/.test(source)) {
    throw new Error('Conflicting useLegacyPackaging setting in generated Android host.')
  }
  if (source.includes(signingMarker)) {
    if (!source.endsWith(signingBlock)) throw new Error('Android release signing marker is inconsistent.')
    source = source.slice(0, -signingBlock.length)
  }
  if (/\bsigningConfigs?\b|\bytomp3Signing\w*\b/.test(source)) {
    throw new Error('Conflicting signing configuration in generated Android host; review the Tauri template.')
  }
  if (source.includes(marker)) {
    if (!/useLegacyPackaging\s*=\s*true/.test(source)) throw new Error('Android runtime packaging marker is inconsistent.')
  } else {
    if (!/\bandroid\s*\{/.test(source)) throw new Error('Generated android block was not found; review the Tauri template.')
    source = source.replace(/\bandroid\s*\{/, match => `${match}\n    ${marker}\n    packaging { jniLibs { useLegacyPackaging = true } }\n`)
  }
  return source + signingBlock
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const file = fileURLToPath(new URL('../src-tauri/gen/android/app/build.gradle.kts', import.meta.url))
  const original = readFileSync(file, 'utf8')
  const configured = configureAndroidHost(original)
  if (configured !== original) writeFileSync(file, configured)
  console.log('Android executable-runtime packaging and release signing configured.')
}
