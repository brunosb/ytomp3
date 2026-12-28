# Desktop runtime updater

Security architecture, public key and signed test fixtures originate from
`brunosb/tanzaku` at `b3e172ef1d8d41497e92d7ecb51a25da027d189a`, specifically
`src-tauri/src/youtube/updater.rs`, `yt-dlp-public.key` and `test-data/SHA2-256SUMS{,.sig}`.
The fixtures describe yt-dlp 2026.10.26; they are not a hardcoded production baseline.

## Build interface

CI must prepare and package these files under Tauri's resource directory `bin/`:

- `yt-dlp.exe`, official Windows x64 executable;
- `yt-dlp.version`, the exact stable release tag (e.g. `2026.12.12`);
- `SHA2-256SUMS` and `SHA2-256SUMS.sig`, from that same official release;
- `qjs.exe`, QuickJS-NG 0.16.2 Windows x64, SHA-256
  `7b27412de844403545bd151fbe49191b4d5b91a9e15b5db7c863fea54639a82b`;
- `ffmpeg.exe`, as before; preserve the corresponding third-party notices.

No `yt-dlp.sha256`/JSON metadata file is required. The included yt-dlp is verified
against the same pinned key and signed manifest as an updated runtime. Its
`--version` output must match the prepared marker; a missing marker is never
silently treated as a known baseline. Old unsigned app-data `yt-dlp.exe` and
`yt-dlp.version` files are intentionally ignored.

This crate requires **stable Rust 1.100+**: Windows uses the stable
`ChildExt::main_thread_handle()` API to retain and resume the real primary thread.
No nightly `spawn_with_attributes` API, thread enumeration or replacement argv
parser is used. Tauri stays on major 2 and the desktop HTTP client stays on
reqwest 0.12. New dependency resolution must be written into
`src-tauri/Cargo.lock` with Cargo before a locked release build.

## Runtime invariants

- Every actual download enters a blocking worker, acquires an OS file lease, and
  checks the official stable `/releases/latest`. Startup checks are optional and
  skip rather than interfere with a busy runtime. A second user download waits
  at most 120 seconds for the lease, then returns a useful busy message.
- The lease covers selection, update and the complete supervised download tree,
  not just the HTTP request or process spawn. Separate app instances use the
  same persistent lock file. Never unlink that lock file.
- Stable tags are strict validated calendar dates. Asset URLs are constructed
  from the official repository, not untrusted release asset links. Requests are
  HTTPS-only, have connect/total timeouts and streamed response caps.
- Detached PGP signature and exact filename checksum precede execution. PE x64
  validation and a bounded `--version` smoke test precede publication. Cached
  runtimes are reauthenticated and reprobed before reuse.
- Verified cache versions at least as new as the known bundle are preferred.
  Published version directories are immutable. Existing directories are never
  overwritten or deleted, including a damaged same-version directory. Such a
  collision produces a warning/fallback rather than replacing an in-use exe.
- `current`/`previous` pointers use synced temporary files and atomic replacement
  (including Windows). Version-directory discovery recovers interrupted pointer
  publication. Pointers alone never authorize an executable or path.
- Network, integrity and smoke failures preserve a working verified runtime and
  appear in both logs and the download completion/error text. If no verified
  runtime works, the operation fails closed. Newer installed versions are never
  replaced with an older version advertised by the server.
- QuickJS is explicitly pinned, smoke-tested and passed using
  `--no-js-runtimes --js-runtimes quickjs:<bundled path>`. Plugins, self-updates
  and remote components are disabled. No claim is made that this alone resolves
  every upstream HTTP 403, token requirement or account restriction.
- Probes time out after 10 seconds. Download commands have a 30-minute deadline
  and 1 MiB output cap. Windows creates the explicit command with
  `CREATE_NO_WINDOW | CREATE_SUSPENDED`, assigns it to a private, non-inheritable
  kill-on-close Job Object, **then** calls `ResumeThread` on its retained primary
  thread handle. The child cannot launch descendants before assignment. A failed
  assignment/resume follows the same fallible cleanup path, including terminating
  a suspended child that was never assigned. `std::Command` continues to own argv
  quoting, environment inheritance/clearing/edits, current-directory handling and
  explicit stdin/null + stdout/stderr capture handles; no shell is introduced.
- Every exit path explicitly finishes cleanup while the OS lease is owned.
  Successful finish requires both a reaped direct child and Job Object accounting
  reporting **zero active processes**, after tree termination. Accounting errors,
  termination errors, child-observation errors and a still-nonempty job after the
  2-second cleanup deadline are failures, not evidence of exit. Errors reach the
  caller even when the original process exited successfully.
- On uncertain cleanup the process/job/primary-thread handles and shared OS lease
  move into a permanent in-process quarantine owner. They are deliberately not
  dropped or unlocked until application restart (there is no unbounded blocking
  cleanup thread). Subsequent work fails closed with a restart message; probe
  failure/fallback cannot turn this into a usable runtime. Drop is emergency
  cleanup for unwinding, not unconditional unlock. The synchronous caller must
  keep `Prepared` alive through `run_download`/QuickJS and probe cleanup (as the
  current command worker does). A weak process-wide lease snapshot is upgraded
  to strong ownership **before** an uncertain error can return or unwind past
  that caller. This also covers a Prepared moved between worker threads without
  extending unrelated leases on normal completion. On a cleanup failure the
  snapshot conservatively retains all still-live leases, so unrelated concurrent
  roots may also remain blocked until restart.
- Capture files avoid pipe-reader deadlocks. Output growth is checked while
  polling and checked again on read. Unix test runners use a dedicated process
  group and require both direct-child reap and `kill(-pgid, 0)` reporting `ESRCH`;
  errors or persistent groups (including unreaped descendants) quarantine the
  lease as above. This is **not** a production Unix containment guarantee:
  descendants can escape a Unix process group via `setsid`/`setpgid`. Only the
  Windows Job Object path is supported for production tree ownership here.

## Tests

Fast **source guards**, not a substitute for executing Rust:

```sh
python -m unittest discover -s tests -p test_desktop_updater.py -v
```

After preparing the Windows runtimes, CI must run:

```sh
cargo test --manifest-path src-tauri/Cargo.toml --lib
```

Once Cargo.lock has been resolved and committed, add `--locked`.

The Rust suite covers signatures (real official signed fixture + mutations),
checksums, PE architecture, version parsing/no downgrade, offline and failed
update fallback, atomic replacement, immutable publication/recovery, bounded
process output/deadlines, and thread/cross-process file leases. Windows-only
checks also authenticate and smoke-test the **actual CI-prepared bundle**, prove
newer signed cache precedence/offline fallback and reject a modified cached exe.
Those actual-bundle checks may skip when bin/ is absent locally, but assert-fail
if it is absent in CI. Windows process tests additionally check the primary
thread's suspend count at a deliberately widened pre-assignment hook, then launch
a fast descendant. They observe a live descendant after normal parent exit and
prove its handle is signaled before unlock, including timeout/output overflow.
Isolated subprocess fault tests inject termination/accounting/child-wait failures,
nonzero membership beyond a shortened cleanup deadline and an unwind before
assignment. They drop the ordinary lease owner and prove a **separate process**
still cannot take the OS lease, while later execution fails closed; application
process exit restores acquisition. Environment clearing/edits, quoted/backslash/
Unicode argv and Unicode/space current-directory behavior are also covered. The
ignored tests are subprocess-only fixtures invoked by acceptance tests, not skipped
acceptance tests.

The native ownership tests must execute on a Windows runner (not merely compile
under a cross target), with Rust 1.100+ and nested Job Object support. CI's stable
1.101 toolchain is sufficient. `cargo test --lib` runs these non-ignored tests and
invokes the ignored fixtures itself. A prepared signed runtime bundle is still
required for the existing bundle authentication tests; process tests themselves
use only the Rust test executable. There are no new crate/Windows feature
dependencies and this process fix does not regenerate Cargo.lock.

Tests never fetch media or invoke any YouTube URL. No native compilation or Rust
test execution was possible in the editing environment: rustc/cargo were absent,
and toolchain installation/build-heavy local work was prohibited.
