import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')

test('release waits for one shared native pipeline and publishes both targets at the tested SHA', () => {
  const workflow = read('../.github/workflows/build.yml')
  assert.match(workflow, /uses: \.\/\.github\/workflows\/android\.yml/)
  assert.match(workflow, /needs: native/)
  assert.match(workflow, /target_commitish: \$\{\{ github.sha \}\}/)
  assert.match(workflow, /YToMP3-Android-ARM64-debug/)
  assert.match(workflow, /YToMP3-Windows-regression/)
  assert.match(workflow, /scripts\/prepare-release.py/)
  assert.match(workflow, /files: release-assets\/\*/)
  assert.match(workflow, /fail_on_unmatched_files: true/)
  assert.match(workflow, /draft: false/)
  assert.match(workflow, /prerelease: false/)
})

test('publication serializes across refs without serializing native builds across refs', () => {
  const workflow = read('../.github/workflows/build.yml')
  const publish = workflow.match(/^  publish:\n([\s\S]*)$/m)?.[1]
  assert.ok(publish, 'publication must have its own job')
  assert.match(publish, /^    concurrency:\n      group: release-publication\n      cancel-in-progress: false$/m,
    'every ref must share one non-cancelling publication lock')
  assert.match(workflow, /^concurrency:\n  group: release-\$\{\{ github.ref \}\}\n  cancel-in-progress: false$/m,
    'workflow-level builds must remain independent across refs')
  const native = workflow.split(/^  native:\n/m)[1]?.split(/^  publish:\n/m)[0]
  assert.ok(native, 'native builds must remain a separate job')
  assert.doesNotMatch(native, /concurrency:/,
    'native builds must not acquire the publication lock')
})

test('tag verification is immediately before the publisher inside the serialized job', () => {
  const workflow = read('../.github/workflows/build.yml')
  const publish = workflow.match(/^  publish:\n([\s\S]*)$/m)?.[1]
  assert.ok(publish, 'publication must have its own job')
  const steps = publish.split(/^      - /m).slice(1)
  const verification = steps.findIndex(step => step.includes('scripts/verify-release-target.py'))
  const publisher = steps.findIndex(step => step.includes('uses: softprops/action-gh-release@v2'))
  assert.notEqual(verification, -1, 'tag verification must run inside the publication job')
  assert.equal(publisher, verification + 1, 'no step may separate tag verification from publication')
})

test('feature validation never publishes automatically; publication is explicit or on main', () => {
  const workflow = read('../.github/workflows/build.yml')
  assert.match(workflow, /branches: \[main\]/)
  assert.match(workflow, /publish:\s+description:[^\n]+\s+type: boolean\s+default: false/)
  assert.match(workflow, /github.event_name == 'push'.*github.ref == 'refs\/heads\/main'/)
  assert.match(workflow, /github.event_name == 'workflow_dispatch'.*inputs.publish == true/)
})

test('native workflow is reusable, builds Windows on main, and does not duplicate main builds', () => {
  const workflow = read('../.github/workflows/android.yml')
  assert.match(workflow, /workflow_call:/)
  assert.match(workflow, /branches: \[feat\/android\]/)
  assert.doesNotMatch(workflow, /if: github.ref != 'refs\/heads\/main'/)
  assert.match(workflow, /cargo test --lib/)
})

test('release version agrees across package and Tauri metadata', () => {
  const pkg = JSON.parse(read('../package.json'))
  const lock = JSON.parse(read('../package-lock.json'))
  const config = JSON.parse(read('../src-tauri/tauri.conf.json'))
  assert.equal(lock.version, pkg.version)
  assert.equal(lock.packages[''].version, pkg.version)
  assert.equal(config.version, pkg.version)
})
