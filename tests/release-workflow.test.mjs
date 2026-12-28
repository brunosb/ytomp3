import assert from 'node:assert/strict'
import { readFileSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { spawnSync } from 'node:child_process'
import { test } from 'node:test'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const caller = read('../.github/workflows/build.yml')
const native = read('../.github/workflows/android.yml')
const job = (workflow, name) => workflow.split(new RegExp(`^  ${name}:\\n`, 'm'))[1]?.split(/^  [a-z][\w-]*:\n/m)[0]
const steps = section => section.split(/^      - /m).slice(1)
const gate = section => section.match(/^    if: (?!>-)(.+)$/m)?.[1] ?? section.match(/^    if: >-\n([\s\S]*?)^    (?:runs-on|needs):/m)?.[1].trim()

test('typed auto/both/android/windows choices resolve once from full event Git history', () => {
  for (const workflow of [caller, native]) {
    assert.match(workflow, /targets:\n\s+description:[^\n]+\n\s+type: choice\n\s+default: auto\n\s+options: \[auto, both, android, windows\]/)
  }
  assert.match(native, /workflow_call:\n\s+inputs:\n\s+targets:\n\s+type: string\n\s+default: auto/)
  assert.match(caller, /uses: \.\/\.github\/workflows\/android\.yml/)
  assert.match(job(native, 'select'), /fetch-depth: 0/)
  assert.match(job(native, 'select'), /scripts\/release-targets.py/)
  assert.match(job(native, 'select'), /--event-path "\$GITHUB_EVENT_PATH"/)
  assert.match(job(native, 'select'), /--head "\$SOURCE_SHA"/)
  assert.match(job(native, 'select'), /--targets "\$REQUESTED_TARGETS"/)
  assert.doesNotMatch(native, /HEAD\^|head\^|paths-ignore:|paths:/)
  assert.match(native, /targets:\n\s+description:[^\n]+\n\s+value: \$\{\{ jobs.select.outputs.targets \}\}/)
})

test('only selected native jobs run and PR never runs signed Android', () => {
  const android = job(native, 'android')
  const windows = job(native, 'windows-regression')
  const runAndroid = new Function('needs', 'github', `return (${gate(android)})`)
  const runWindows = new Function('needs', `return (${gate(windows)})`)
  for (const targets of ['none', 'android', 'windows', 'both']) {
    const needs = { select: { outputs: { android: String(['android', 'both'].includes(targets)), windows: String(['windows', 'both'].includes(targets)) } } }
    for (const event_name of ['push', 'workflow_dispatch', 'pull_request']) {
      assert.equal(runAndroid(needs, { event_name }), event_name !== 'pull_request' && ['android', 'both'].includes(targets))
      assert.equal(runWindows(needs), ['windows', 'both'].includes(targets))
    }
  }
  for (const section of [android, windows]) {
    assert.match(section, /needs: \[verify, select\]/)
    assert.doesNotMatch(section, /continue-on-error|inputs.targets/)
  }
  // Pure verification must survive docs-only selection and run without signing secrets.
  const verify = job(native, 'verify')
  assert.doesNotMatch(verify, /if:|needs:|secrets\./)
  for (const command of ['npm test', 'python3 -m unittest discover -s tests', 'npm run build:ui']) assert.ok(verify.includes(command))
  for (const section of ['select', 'verify', 'android', 'windows-regression']) {
    assert.match(job(native, section), /ref: \$\{\{ github.event.pull_request.head.sha \|\| github.sha \}\}/)
  }
})

test('completion gate executes exact success/skip truth table, not opposite-platform pass-through', t => {
  const temp = mkdtempSync(join(tmpdir(), 'release-gate-'))
  t.after(() => rmSync(temp, { recursive: true, force: true }))
  const output = join(temp, 'output')
  const ready = job(native, 'release-ready')
  assert.ok(ready)
  assert.match(ready, /if: always\(\)/)
  assert.match(ready, /needs: \[select, verify, android, windows-regression\]/)
  const script = ready.split('        run: |\n')[1].split('\n').map(line => line.slice(10)).join('\n')
  for (const targets of ['android', 'windows', 'both', 'none', 'invalid']) {
    for (const android of ['success', 'failure', 'cancelled', 'skipped']) {
      for (const windows of ['success', 'failure', 'cancelled', 'skipped']) {
        const expected = {
          android: android === 'success' && windows === 'skipped',
          windows: windows === 'success' && android === 'skipped',
          both: android === 'success' && windows === 'success',
          none: android === 'skipped' && windows === 'skipped',
        }[targets] ?? false
        writeFileSync(output, '')
        const result = spawnSync('bash', ['-e', '-c', script], { encoding: 'utf8', env: {
          ...process.env, TARGETS: targets, SELECT_RESULT: 'success', VERIFY_RESULT: 'success',
          ANDROID_RESULT: android, WINDOWS_RESULT: windows, GITHUB_OUTPUT: output, IS_PR: 'false',
        } })
        assert.equal(result.status === 0, expected, `${targets}: ${android}/${windows}: ${result.stderr}`)
        if (expected) assert.match(readFileSync(output, 'utf8'), new RegExp(`ready=${targets !== 'none'}`))
      }
    }
  }
  for (const targets of ['android', 'windows', 'both', 'none', 'invalid']) {
    for (const android of ['success', 'failure', 'cancelled', 'skipped']) {
      for (const windows of ['success', 'failure', 'cancelled', 'skipped']) {
        writeFileSync(output, '')
        const result = spawnSync('bash', ['-e', '-c', script], { encoding: 'utf8', env: { ...process.env,
          TARGETS: targets, SELECT_RESULT: 'success', VERIFY_RESULT: 'success',
          ANDROID_RESULT: android, WINDOWS_RESULT: windows, GITHUB_OUTPUT: output, IS_PR: 'true',
        } })
        const expected = targets !== 'invalid' && android === 'skipped' &&
          windows === (['windows', 'both'].includes(targets) ? 'success' : 'skipped')
        assert.equal(result.status === 0, expected, `PR ${targets}: ${android}/${windows}`)
        if (expected) assert.match(readFileSync(output, 'utf8'), /ready=false/)
      }
    }
  }
  for (const [select, verify] of [['failure', 'success'], ['success', 'skipped'], ['cancelled', 'success']]) {
    const result = spawnSync('bash', ['-e', '-c', script], { env: { ...process.env,
      TARGETS: 'windows', SELECT_RESULT: select, VERIFY_RESULT: verify,
      ANDROID_RESULT: 'skipped', WINDOWS_RESULT: 'success', GITHUB_OUTPUT: output, IS_PR: 'false' } })
    assert.notEqual(result.status, 0)
  }
})

test('publisher requires native success and explicit ready output; never publishes PR or none', () => {
  const publish = job(caller, 'publish')
  assert.match(publish, /needs: native/)
  assert.match(publish, /needs.native.outputs.ready == 'true'/)
  const canPublish = new Function('needs', 'github', 'inputs', `return (${gate(publish)})`)
  for (const result of ['success', 'failure', 'cancelled', 'skipped']) {
    for (const ready of ['true', 'false', undefined]) {
      const needs = { native: { result, outputs: { ready } } }
      const eligible = result === 'success' && ready === 'true'
      assert.equal(canPublish(needs, { event_name: 'push', ref: 'refs/heads/main' }, {}), eligible)
      assert.equal(canPublish(needs, { event_name: 'workflow_dispatch' }, { publish: true }), eligible)
      assert.equal(canPublish(needs, { event_name: 'workflow_dispatch' }, { publish: false }), false)
      assert.equal(canPublish(needs, { event_name: 'pull_request' }, { publish: true }), false)
      assert.equal(canPublish(needs, { event_name: 'push', ref: 'refs/heads/feature' }, {}), false)
    }
  }
  assert.match(publish, /RELEASE_TARGETS: \$\{\{ needs.native.outputs.targets \}\}/)
  const downloads = steps(publish).filter(step => step.includes('uses: actions/download-artifact@v4'))
  assert.equal(downloads.length, 2)
  for (const targets of ['android', 'windows', 'both']) {
    for (const platform of ['Android', 'Windows']) {
      const download = downloads.find(step => step.includes(`YToMP3-${platform}-`))
      const condition = download.match(/^        if: (.+)$/m)[1]
      const enabled = new Function('env', `return (${condition})`)({ RELEASE_TARGETS: targets })
      assert.equal(enabled, targets === 'both' || targets === platform.toLowerCase())
      assert.doesNotMatch(download, /run-id:|repository:|github-token:/)
    }
  }
  assert.match(publish, /native_args\+=\(--android incoming\/android\)/)
  assert.match(publish, /native_args\+=\(--windows incoming\/windows\)/)
  assert.match(publish, /--targets "\$RELEASE_TARGETS"/)
  assert.match(publish, /--run-id "\$GITHUB_RUN_ID"/)
  assert.match(publish, /target_commitish: \$\{\{ github.sha \}\}/)
  assert.match(publish, /tag_name: v\$\{\{ steps.version.outputs.version \}\}/)
  assert.match(publish, /package.json/)
  assert.match(publish, /files: release-assets\/\*/)
  assert.match(publish, /fail_on_unmatched_files: true/)
  assert.match(publish, /draft: false/)
  assert.match(publish, /prerelease: false/)
  assert.match(publish, /deferred|adiad/i)
  assert.match(publish, /github.com\/brunosb\/ytomp3\/releases/)
  assert.doesNotMatch(publish, /continue-on-error|releases\/download\//)
})

test('publication retains its global non-cancelling lock and immediate tag/asset guard', () => {
  const publish = job(caller, 'publish')
  assert.match(publish, /^    concurrency:\n      group: release-publication\n      cancel-in-progress: false$/m)
  assert.match(caller, /^concurrency:\n  group: release-\$\{\{ github.ref \}\}\n  cancel-in-progress: false$/m)
  assert.doesNotMatch(job(caller, 'native'), /concurrency:/)
  const list = steps(publish)
  const guard = list.findIndex(step => step.includes('scripts/verify-release-target.py'))
  const publisher = list.findIndex(step => step.includes('uses: softprops/action-gh-release@v2'))
  assert.ok(guard >= 0)
  assert.equal(publisher, guard + 1)
  assert.match(list[guard], /GITHUB_TOKEN: \$\{\{ github.token \}\}/)
  assert.match(list[guard], /--assets release-assets/)
  for (const step of list.filter((_, index) => index !== guard)) assert.doesNotMatch(step, /GITHUB_TOKEN:|github\.token/)
})

test('only trusted selected Android build receives four explicit signing secrets', () => {
  const names = ['ANDROID_KEYSTORE_BASE64', 'ANDROID_KEYSTORE_PASSWORD', 'ANDROID_KEY_ALIAS', 'ANDROID_KEY_PASSWORD']
  const declarations = native.split('  workflow_call:\n')[1]?.split(/^permissions:/m)[0]
  for (const name of names) {
    assert.match(declarations, new RegExp(`${name}:\\n\\s+required: false`), 'Windows-only must not require signing secrets')
    assert.ok(caller.includes(name + ': ${{ secrets.' + name + ' }}'))
  }
  assert.doesNotMatch(caller, /secrets: inherit/)
  const android = job(native, 'android')
  const list = steps(android)
  const signed = list.find(step => step.includes('python3 scripts/build-android-release.py'))
  for (const name of names) assert.ok(signed.includes('${{ secrets.' + name + ' }}'))
  for (const step of list.filter(step => step !== signed)) assert.doesNotMatch(step, /secrets\.ANDROID_/)
  assert.match(android, /if: always\(\)[\s\S]*ytomp3-signing-/)
  assert.doesNotMatch(android, /echo[^\n]*ANDROID_KEY|GITHUB_ENV[^\n]*ANDROID_KEY/)
})

test('Android upload keeps all locked Kotlin/signature/native/ZIP-constructor barriers', () => {
  const list = steps(job(native, 'android'))
  const signature = list.findIndex(step => step.includes('python3 scripts/verify-android-release.py'))
  const zip = list.findIndex(step => step.includes('scripts/verify-zip-extra-field-constructors.py'))
  const upload = list.findIndex(step => step.includes('name: YToMP3-Android-ARM64-release'))
  const kotlin = list.findIndex(step => step.includes(':tauri-plugin-mobile-download:testDebugUnitTest'))
  assert.ok(signature > kotlin && kotlin >= 0 && zip > signature && upload > zip)
  assert.match(list[signature], /--output verified-android --commit "\$GITHUB_SHA"/)
  assert.match(list[upload], /if: success\(\) && steps.zip-extra-fields.outcome == 'success'/)
  assert.match(list[upload], /path: verified-android\/\*/)
  assert.doesNotMatch(list[upload], /if: always|outputs\/apk/)
  assert.doesNotMatch(native, /YToMP3-Android-ARM64-debug|npm run android:build:debug/)
  assert.match(native, /cargo fetch --locked --target aarch64-linux-android/)
})

test('Windows barriers remain mandatory and producer records exact source/run/hash after build', () => {
  const windows = job(native, 'windows-regression')
  assert.match(windows, /cargo test --lib --locked/)
  assert.match(windows, /npm run tauri:build -- -- --locked/)
  assert.equal((native.match(/git diff --exit-code -- src-tauri\/Cargo.lock/g) ?? []).length, 2)
  const list = steps(windows)
  const build = list.findIndex(step => step.includes('npm run tauri:build'))
  const receipt = list.findIndex(step => step.includes('--record-windows'))
  const upload = list.findIndex(step => step.includes('name: YToMP3-Windows-regression'))
  assert.ok(build >= 0 && receipt > build && upload > receipt)
  assert.match(list[receipt], /--commit "\$env:SOURCE_SHA"/)
  assert.match(list[receipt], /SOURCE_SHA: \$\{\{ github.event.pull_request.head.sha \|\| github.sha \}\}/)
  assert.match(list[receipt], /--run-id "\$env:GITHUB_RUN_ID"/)
  assert.match(list[upload], /windows-build.json/)
  assert.match(list[upload], /nsis\/\*.exe/)
})

test('feature validation does not publish or duplicate main; versions stay synchronized', () => {
  assert.match(caller, /branches: \[main\]/)
  assert.match(caller, /publish:\s+description:[^\n]+\s+type: boolean\s+default: false/)
  assert.match(native, /branches: \[feat\/android\]/)
  assert.match(native, /pull_request:/)
  const pkg = JSON.parse(read('../package.json'))
  const lock = JSON.parse(read('../package-lock.json'))
  const config = JSON.parse(read('../src-tauri/tauri.conf.json'))
  assert.equal(lock.version, pkg.version)
  assert.equal(lock.packages[''].version, pkg.version)
  assert.equal(config.version, pkg.version)
})

test('docs describe automatic scopes, semantic version filtering, and pending main authorization', () => {
  for (const path of ['../README.md', '../docs/ANDROID.md']) {
    const text = read(path)
    assert.match(text, /targets=auto/)
    assert.match(text, /targets=windows/)
    assert.match(text, /version-only/)
    assert.match(text, /0\.1\.5/)
    assert.match(text, /autoriza[çc][ãa]o.*main|main.*autoriza[çc][ãa]o/i)
    assert.doesNotMatch(text, /main.*sempre usam `both`|targets=both.*por padrão|execução em aparelho físico.*pendente/i)
  }
})
