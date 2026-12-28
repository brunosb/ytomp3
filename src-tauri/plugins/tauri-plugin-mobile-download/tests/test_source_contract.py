"""SDK-free source guards, NOT Kotlin execution or Android runtime tests."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
KOTLIN = ROOT / 'android/src/main/java/com/bruno/ytomp3/download'


def source(name):
    path = KOTLIN / name
    return path.read_text() if path.exists() else ''


class SourceContract(unittest.TestCase):
    def test_update_is_bounded_transactional_and_before_download(self):
        service = source('DownloadService.kt')
        self.assertIn('runtimeGate.run', service, 'No update/download exclusion gate')
        self.assertLess(service.index('runtimeGate.run'), service.index('engine.execute('))
        self.assertIn('AndroidRuntimeTransaction', service)
        self.assertIn('updateResult.message', service, 'Fallback warning must persist through status/terminal success')
        self.assertIn('timeoutMs', source('ProcessGroupRunner.kt'))
        adapter = source('AndroidRuntimeTransaction.kt')
        for item in ['60_000', '15_000', 'ATOMIC_MOVE', 'REPLACE_EXISTING', 'fd.sync()', '--version']:
            self.assertIn(item, adapter)
        self.assertIn('"--remote-components", "ejs:github"', source('AndroidEngine.kt'))

    def test_process_ownership_is_os_group_not_upstream_uuid(self):
        runner = source('ProcessGroupRunner.kt')
        self.assertIn('LAUNCH_SCRIPT', runner, 'No owned OS process-group runner')
        for expected in ['check(signals.exists(pid))', 'signals.signal(group, 15)',
                         'signals.signal(group, 9)', 'signals.exists(group)',
                         'safeToClean', 'GO\\n', 'TimeUnit.MILLISECONDS']:
            self.assertIn(expected, runner)
        self.assertIn('mobile-download-output-close', runner,
                      'Closing a blocked Process pipe must not block the worker indefinitely')
        service = source('DownloadService.kt')
        self.assertNotIn('YoutubeDL.execute', service)
        self.assertNotIn('YoutubeDL.destroyProcessById', service)
        self.assertIn('engine.safeToClean', service)
        self.assertIn('if (!engine.safeToClean)', service, 'Unconfirmed termination must not be reported merely as stopped')
        adapter = source('AndroidEngine.kt')
        self.assertIn('Os.kill(-pgid, signal)', adapter)
        self.assertIn('OsConstants.ESRCH', adapter)
        self.assertIn('/system/bin/toybox', adapter)

    def test_conversion_is_an_explicit_output_event_not_download_percent(self):
        output = source('EngineOutput.kt')
        self.assertIn('__MD_CONVERT__', output, 'No explicit conversion event parser')
        self.assertIn('converting = true', output)
        service = source('DownloadService.kt')
        self.assertNotIn('progress >= 100f', service)
        self.assertIn('EngineOutput()', service)
        policy = source('DownloadPolicy.kt')
        self.assertIn('post_process:__MD_CONVERT__', policy)
        self.assertIn('--no-simulate', policy)
        self.assertIn('"--progress" to null', policy, '--print implies quiet unless progress is explicitly forced')

    def test_pending_start_is_held_across_permission_and_async_start(self):
        bridge = source('MobileDownloadPlugin.kt')
        self.assertIn('private val pendingStart = AtomicBoolean(false)', bridge,
                      'Duplicate permission requests can replace the original Tauri callback')
        entry = bridge[bridge.index('@Command fun downloadMp3'):bridge.index('@PermissionCallback')]
        self.assertLess(entry.index('pendingStart.compareAndSet(false, true)'), entry.index('invoke.parseArgs'))
        self.assertIn('pendingStart.set(false)', entry)
        permission = bridge[bridge.index('@PermissionCallback'):bridge.index('private fun startDownload')]
        self.assertIn('pendingStart.set(false)', permission)
        start = bridge[bridge.index('private fun startDownload'):]
        self.assertIn('finally { pendingStart.set(false) }', start)

    def test_folder_change_cleans_journal_before_revoking_old_grant(self):
        transition = source('FolderTransition.kt')
        self.assertIn('cleanup()', transition, 'Folder change has no journal cleanup gate')
        self.assertLess(transition.index('acquire()'), transition.index('cleanup()'),
                        'Reselecting an externally revoked old folder must restore its grant before cleanup')
        self.assertLess(transition.index('cleanup()'), transition.index('persist()'))
        self.assertLess(transition.index('persist()'), transition.index('release(current)'))
        self.assertIn('FolderTransition.replace', source('SafStorage.kt'))
        store = source('JobStore.kt')
        self.assertNotIn('@Synchronized private fun retryPartialCleanup', store)
        self.assertIn('CommandIo.reads.execute', source('MobileDownloadPlugin.kt'))

    def test_policy_has_strict_video_validation_and_fixed_options(self):
        code = source('DownloadPolicy.kt')
        self.assertIn('URI(input)', code, 'URL policy is not implemented')
        for expected in ['uri.rawUserInfo == null', 'uri.port == -1',
                         '"youtube.com"', '"www.youtube.com"', '"m.youtube.com"',
                         '"music.youtube.com"', '"youtu.be"', '[A-Za-z0-9_-]{11}',
                         'https://www.youtube.com/watch?v=$id',
                         '"--ignore-config"', '"--no-playlist"', '"--no-cache-dir"',
                         '"--extract-audio"', '"--audio-format" to "mp3"',
                         '"--audio-quality" to "0"', '"--restrict-filenames"',
                         '"--no-overwrites"', '"--socket-timeout" to "30"']:
            self.assertIn(expected, code)
        # EJS permission is a fixed official-only engine flag, never caller-controlled policy.
        adapter = source('AndroidEngine.kt')
        self.assertIn('"--remote-components", "ejs:github"', adapter)
        self.assertNotIn('youtube-ejs:dev', adapter)
        self.assertNotIn('"--extractor-args"', code)
        self.assertIn('fun safeMp3Name', code)
        self.assertIn('fun onlyMp3', code)
        self.assertIn('canonicalFile.parentFile', code)

    def test_saf_export_and_process_recovery_are_scoped(self):
        saf = source('SafStorage.kt')
        self.assertIn('takePersistableUriPermission', saf, 'SAF storage is missing')
        for expected in ['persistedUriPermissions', 'DocumentsContract.isTreeUri',
                         'DocumentsContract.createDocument', '"audio/mpeg"',
                         'openOutputStream', '.use {', 'input.copyTo(output)',
                         'DocumentsContract.deleteDocument', 'JobStore.recordExport']:
            self.assertIn(expected, saf)
        store = source('JobStore.kt')
        for expected in ['@Synchronized', 'processToken', '"owner"',
                         '"interrupted"', 'liveJob', '.commit()', 'recover',
                         'UUID.fromString', '"mobile-download-jobs"', '"export_uri"']:
            self.assertIn(expected, store)
        self.assertNotIn('cacheDir.deleteRecursively', store)
        self.assertNotIn('filesDir.deleteRecursively', store)

    def test_engine_runs_in_foreground_service_with_cancellation(self):
        code = source('DownloadService.kt')
        self.assertIn('class DownloadService : Service()', code, 'Foreground engine is missing')
        for expected in ['START_NOT_STICKY', 'startForeground(', 'NotificationChannel(',
                         'FOREGROUND_SERVICE_TYPE_DATA_SYNC', 'FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING',
                         'override fun onTimeout', 'ACTION_STOP', 'AtomicBoolean',
                         'Thread(', 'YoutubeDL.init(', 'FFmpeg.init(',
                         'engine.execute(', 'AndroidEngine.command',
                         'DownloadPolicy.videoUrl',
                         'DownloadPolicy.onlyMp3', 'SafStorage.export(', 'finally',
                         'JobStore.cleanupDirectory', 'JobStore.release', 'stopSelf',
                         'postDelayed', 'JobStore.discardExport']:
            self.assertIn(expected, code)
        # The wrapper's destructive updater is intentionally NOT used; bounded staging is.
        self.assertNotIn('YoutubeDL.updateYoutubeDL(', code)
        self.assertIn('TransactionalRuntimeUpdater(', code)
        self.assertIn('runtimeGate.run', code)
        manifest = (ROOT / 'android/src/main/AndroidManifest.xml').read_text()
        for expected in ['android.permission.FOREGROUND_SERVICE',
                         'android.permission.FOREGROUND_SERVICE_DATA_SYNC',
                         'android.permission.FOREGROUND_SERVICE_MEDIA_PROCESSING',
                         'android.permission.POST_NOTIFICATIONS',
                         'android:exported="false"', 'dataSync|mediaProcessing',
                         'android:extractNativeLibs="true"']:
            self.assertIn(expected, manifest)
        self.assertNotIn('MANAGE_EXTERNAL_STORAGE', manifest)
        self.assertNotIn('READ_EXTERNAL_STORAGE', manifest)

    def test_bridge_preserves_public_contract_and_requests_notification_permission(self):
        code = source('MobileDownloadPlugin.kt')
        self.assertIn('class MobileDownloadPlugin', code, 'Native Tauri bridge is missing')
        for expected in ['@TauriPlugin', '@ActivityCallback', 'result: ActivityResult',
                         'Intent.ACTION_OPEN_DOCUMENT_TREE', 'FLAG_GRANT_PERSISTABLE_URI_PERMISSION',
                         'requestPermissionForAlias', '@PermissionCallback',
                         'Manifest.permission.POST_NOTIFICATIONS', 'startForegroundService(',
                         'JobStore.reserve', 'JobStore.status', 'JSONObject.NULL']:
            self.assertIn(expected, code)
        rust = (ROOT / 'src/lib.rs').read_text()
        build = (ROOT / 'build.rs').read_text()
        defaults = (ROOT / 'permissions/default.toml').read_text()
        commands = ['get_download_folder', 'choose_download_folder', 'download_mp3', 'get_download_status']
        for command in commands:
            self.assertRegex(rust, rf'async fn {command}[<(]')
            self.assertIn('"' + command + '"', build)
            self.assertIn('allow-' + command.replace('_', '-'), defaults)
        self.assertIn('register_android_plugin("com.bruno.ytomp3.download", "MobileDownloadPlugin")', rust)
        self.assertIn('spawn_blocking', rust)
        self.assertIn('Builder::new("mobile-download")', rust)
        self.assertIn('.android_path("android")', build)
        gradle = (ROOT / 'android/build.gradle.kts').read_text()
        self.assertIn('io.github.junkfood02.youtubedl-android:library:0.18.1', gradle)
        self.assertIn('io.github.junkfood02.youtubedl-android:ffmpeg:0.18.1', gradle)
        self.assertIn('project(":tauri-android")', gradle)
        self.assertIn('minSdk = 26', gradle)
        self.assertIn('useLegacyPackaging = true', gradle)

    def test_default_ports_match_frontend_policy(self):
        code = source('DownloadPolicy.kt')
        self.assertIn('uri.port == 80', code, 'Explicit HTTP default port must be accepted')
        self.assertIn('uri.port == 443', code)

    def test_start_persists_before_resolving_job_and_errors_cannot_turn_done(self):
        bridge = source('MobileDownloadPlugin.kt')
        start = bridge[bridge.index('private fun startDownload'):]
        self.assertLess(start.index('JobStore.reserve'), start.index('startForegroundService'))
        self.assertLess(start.index('startForegroundService'), start.index('invoke.resolve'))
        store = source('JobStore.kt')
        finish = store[store.index('@Synchronized fun finish'):store.index('@Synchronized fun release')]
        self.assertIn('"state", "idle") != "downloading"', finish,
                      'A canceled/error job must not later become done')

    def test_cancel_export_and_cache_cleanup_cannot_escape_job(self):
        service = source('DownloadService.kt')
        self.assertIn('success = JobStore.finish(', service,
                      'Only a committed done transition can retain the exported MP3')
        store = source('JobStore.kt')
        self.assertIn('Files.walkFileTree', store, 'Cleanup must not follow symlinks out of a job')
        progress = store[store.index('@Synchronized fun progress'):store.index('@Synchronized fun finish')]
        self.assertIn('"state", "idle") != "downloading"', progress)

    def test_main_thread_state_reads_do_not_wait_for_provider_io(self):
        store = source('JobStore.kt')
        self.assertTrue('@Volatile private var liveJob' in store, 'Live job reads must be nonblocking')
        self.assertNotIn('@Synchronized fun isActive', store)
        self.assertNotIn('@Synchronized fun owns', store)
        service = source('DownloadService.kt')
        report = service[service.index('private fun report'):service.index('private fun notification')]
        self.assertTrue('main.post' in report and '!stopped.get()' in report,
                        'Late callbacks must not resurrect a stopped notification')

    def test_recovery_status_never_waits_for_an_offline_document_provider(self):
        store = source('JobStore.kt')
        recover = store[store.index('@Synchronized fun recover'):store.index('@Synchronized fun status')]
        self.assertNotIn('DocumentsContract.deleteDocument', recover,
                         'Cold-start status recovery must not block on a cloud provider')
        reserve = store[store.index('fun reserve'):store.index('@Synchronized fun progress')]
        self.assertTrue('cleanupDirectory(context, previous)' in reserve,
                        'Do not forget an old cache directory when admitting the next job')


if __name__ == '__main__':
    unittest.main()
