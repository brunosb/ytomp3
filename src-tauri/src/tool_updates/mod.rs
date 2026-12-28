//! yt-dlp runtime ownership and authenticated updates, independent of Tauri.
//! Security architecture adapted from brunosb/tanzaku at
//! b3e172ef1d8d41497e92d7ecb51a25da027d189a (pinned key + detached signed sums).
//! Never run yt-dlp's self updater or trust the old unsigned yt-dlp.version cache.
mod process;
mod quarantine;
mod security;

use fs2::FileExt;
use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
    sync::{Arc, atomic::{AtomicBool, Ordering}},
    time::{Duration, Instant},
};

const API: &str = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest";
const MAX_EXE: u64 = 100 * 1024 * 1024;
const MAX_SUMS: u64 = 64 * 1024;
const MAX_API: u64 = 1024 * 1024;
const PROBE_TIMEOUT: Duration = Duration::from_secs(10);
const LOCK_TIMEOUT: Duration = Duration::from_secs(120);

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub struct Version([u32; 3]);

impl Version {
    fn parse(value: &str) -> Result<Self, String> {
        let bytes = value.as_bytes();
        if bytes.len() != 10 || bytes[4] != b'.' || bytes[7] != b'.'
            || !bytes.iter().enumerate().all(|(i, c)| i == 4 || i == 7 || c.is_ascii_digit())
        {
            return Err("Versão estável do yt-dlp inválida.".into());
        }
        let year: u32 = value[..4].parse().map_err(|_| "Ano inválido")?;
        let month: u32 = value[5..7].parse().map_err(|_| "Mês inválido")?;
        let day: u32 = value[8..].parse().map_err(|_| "Dia inválido")?;
        let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
        let days = match month { 2 if leap => 29, 2 => 28, 4 | 6 | 9 | 11 => 30, 1..=12 => 31, _ => 0 };
        if year < 2000 || day == 0 || day > days {
            return Err("Data da versão do yt-dlp inválida.".into());
        }
        Ok(Self([year, month, day]))
    }
}

impl std::fmt::Display for Version {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{:04}.{:02}.{:02}", self.0[0], self.0[1], self.0[2])
    }
}

#[derive(Clone, Debug)]
pub struct Runtime {
    pub path: PathBuf,
    pub version: Version,
}

/// Kept alive through the entire download, including FFmpeg and process cleanup.
/// File locking also covers separate application instances and startup threads.
pub struct Prepared {
    pub runtime: Runtime,
    pub warning: Option<String>,
    _lease: Lease,
}

struct LeaseState { _file: File, uncertain: AtomicBool }
impl LeaseState {
    fn check(&self) -> Result<(), String> {
        if self.uncertain.load(Ordering::Acquire) {
            Err("Não foi possível confirmar o encerramento dos componentes. O bloqueio foi preservado; reinicie o YToMP3 antes de tentar novamente.".into())
        } else { Ok(()) }
    }
}
struct Lease { state: Arc<LeaseState> }
impl Lease {
    fn check(&self) -> Result<(), String> { self.state.check() }
    fn acquire(root: &Path, timeout: Duration) -> Result<Self, String> {
        fs::create_dir_all(root).map_err(|e| format!("Pasta de atualização: {e}"))?;
        let file = OpenOptions::new().read(true).write(true).create(true).truncate(false)
            .open(root.join("runtime.lock")).map_err(|e| format!("Bloqueio do yt-dlp: {e}"))?;
        let start = Instant::now();
        loop {
            let _known_leases = quarantine::holds()?; // Same-process quarantine must fail promptly, not wait 120s.
            match file.try_lock_exclusive() {
                Ok(()) => {
                    let state = Arc::new(LeaseState { _file: file, uncertain: AtomicBool::new(false) });
                    quarantine::register(&state);
                    return Ok(Self { state });
                }
                Err(error) if error.kind() == std::io::ErrorKind::WouldBlock
                    || error.raw_os_error() == fs2::lock_contended_error().raw_os_error() => {
                    if start.elapsed() >= timeout {
                        return Err("O yt-dlp está ocupado com outro download/atualização. Aguarde e tente novamente.".into());
                    }
                    std::thread::sleep(Duration::from_millis(25));
                }
                Err(error) => return Err(format!("Não foi possível bloquear o yt-dlp: {error}")),
            }
        }
    }
}
// Normal last-owner close unlocks. Uncertain process owners retain the Arc until app restart.
// Never unlink runtime.lock or explicitly unlock a shared file description.

fn newest(runtimes: Vec<Runtime>) -> Option<Runtime> {
    runtimes.into_iter().max_by_key(|runtime| runtime.version)
}
fn needs_update(latest: Version, current: Option<&Runtime>) -> bool {
    current.map_or(true, |runtime| latest > runtime.version)
}

fn read_bounded(reader: impl Read, limit: u64) -> Result<Vec<u8>, String> {
    let mut bytes = Vec::new();
    reader.take(limit + 1).read_to_end(&mut bytes).map_err(|e| e.to_string())?;
    if bytes.len() as u64 > limit {
        return Err("Resposta de atualização excedeu o limite de tamanho.".into());
    }
    Ok(bytes)
}

fn read_small(path: &Path, limit: u64) -> Result<Vec<u8>, String> {
    read_bounded(File::open(path).map_err(|e| format!("{}: {e}", path.display()))?, limit)
}

fn stable_release(bytes: &[u8]) -> Result<Version, String> {
    let release: serde_json::Value = serde_json::from_slice(bytes).map_err(|e| e.to_string())?;
    if release["draft"].as_bool() != Some(false) || release["prerelease"].as_bool() != Some(false) {
        return Err("A resposta oficial não identifica uma versão estável publicada.".into());
    }
    Version::parse(release["tag_name"].as_str().ok_or("Versão oficial indisponível.")?)
}

struct HttpSource { client: reqwest::blocking::Client }
impl HttpSource {
    fn new() -> Result<Self, String> {
        Ok(Self { client: reqwest::blocking::Client::builder()
            .user_agent(concat!("YToMP3/", env!("CARGO_PKG_VERSION")))
            .https_only(true)
            .connect_timeout(Duration::from_secs(8))
            .timeout(Duration::from_secs(45))
            .redirect(reqwest::redirect::Policy::limited(5))
            .build().map_err(|e| e.to_string())? })
    }
    fn fetch(&self, url: &str, limit: u64) -> Result<Vec<u8>, String> {
        let response = self.client.get(url).send().and_then(|r| r.error_for_status())
            .map_err(|e| format!("Falha ao consultar atualização oficial: {e}"))?;
        if response.content_length().is_some_and(|length| length > limit) {
            return Err("Resposta oficial excedeu o limite de tamanho.".into());
        }
        read_bounded(response, limit)
    }
    fn latest(&self) -> Result<Version, String> { stable_release(&self.fetch(API, MAX_API)?) }
}

fn cached_versions(root: &Path) -> Result<Vec<Version>, String> {
    // Scanning makes interrupted pointer publication recoverable. A pointer is never authority
    // for a path, hash or version; all candidate directories are authenticated again.
    let mut versions = Vec::new();
    for entry in fs::read_dir(root).map_err(|e| e.to_string())?.take(4096) {
        let entry = entry.map_err(|e| e.to_string())?;
        if !entry.file_type().map_err(|e| e.to_string())?.is_dir() { continue; }
        if let Some(name) = entry.file_name().to_str() {
            if let Ok(version) = Version::parse(name) { versions.push(version); }
        }
    }
    versions.sort_unstable_by(|a, b| b.cmp(a));
    versions.dedup();
    // Bound repeated hashing/probes for corrupt caches. Keep directories immutable, even when
    // an older application instance might still be executing them. No in-use file deletion.
    versions.truncate(32);
    Ok(versions)
}

fn bundled_metadata(bundled: &Path) -> Result<Version, String> {
    let parent = bundled.parent().ok_or("Pasta do yt-dlp incluído inválida.")?;
    let version = read_small(&parent.join("yt-dlp.version"), 64)?;
    Version::parse(std::str::from_utf8(&version).map_err(|e| e.to_string())?.trim())
}

fn probe(path: &Path, version: Version) -> Result<(), String> {
    let mut command = std::process::Command::new(path);
    command.args(["--ignore-config", "--no-plugin-dirs", "--no-update", "--version"]);
    let output = process::run(&mut command, PROBE_TIMEOUT, 64 * 1024)?;
    if !output.status.success() || String::from_utf8_lossy(&output.stdout).trim() != version.to_string() {
        return Err(format!("O yt-dlp {version} não passou no teste --version."));
    }
    Ok(())
}

fn local_runtime(root: &Path, bundled: &Path) -> (Option<Runtime>, Vec<String>) {
    let mut errors = Vec::new();
    let metadata = match bundled_metadata(bundled) {
        Ok(metadata) => Some(metadata),
        Err(error) => { errors.push(error); None }
    };
    let mut candidates = Vec::new();
    // Never execute an older cached runtime than the known bundled baseline.
    match cached_versions(root) {
        Ok(versions) => for version in versions {
            if metadata.as_ref().is_some_and(|baseline| version < *baseline) { continue; }
            let verified = security::verify_cached(&root.join(version.to_string()))
                .and_then(|path| { probe(&path, version)?; Ok(path) });
            match verified {
                Ok(path) => { candidates.push(Runtime { path, version }); break; }
                Err(error) => errors.push(format!("Cache {version} rejeitado: {error}")),
            }
        },
        Err(error) => errors.push(format!("Cache indisponível: {error}")),
    }
    // A verified newer cached runtime must win even if bundle files are unavailable.
    if candidates.is_empty() {
        if let Some(version) = metadata {
            let verified = security::verify_cached(bundled.parent().unwrap_or(Path::new(".")))
                .and_then(|path| probe(&path, version));
            match verified {
                Ok(()) => candidates.push(Runtime { path: bundled.to_owned(), version }),
                Err(error) => errors.push(format!("yt-dlp incluído rejeitado: {error}")),
            }
        }
    }
    (newest(candidates), errors)
}

fn write_pointer(root: &Path, name: &str, version: Version) -> Result<(), String> {
    let mut pointer = tempfile::NamedTempFile::new_in(root).map_err(|e| e.to_string())?;
    pointer.write_all(version.to_string().as_bytes()).map_err(|e| e.to_string())?;
    pointer.as_file().sync_all().map_err(|e| e.to_string())?;
    // tempfile uses an atomic replacement on Windows too. Never delete the old pointer first.
    pointer.persist(root.join(name)).map_err(|e| e.to_string())?;
    Ok(())
}

fn publish(staging: tempfile::TempDir, root: &Path, version: Version, previous: Option<Version>) -> Result<PathBuf, String> {
    let destination = root.join(version.to_string());
    // This version may be in use. Do not overwrite, truncate or delete it, even if invalid.
    if destination.exists() {
        return Err(format!("A pasta imutável do yt-dlp {version} já existe; versão preservada."));
    }
    fs::rename(staging.path(), &destination).map_err(|e| format!("Publicação do yt-dlp: {e}"))?;
    if let Some(previous) = previous { write_pointer(root, "previous", previous)?; }
    write_pointer(root, "current", version)?;
    Ok(destination.join("yt-dlp.exe"))
}

fn install(source: &HttpSource, root: &Path, version: Version, current: Option<&Runtime>) -> Result<Runtime, String> {
    let base = format!("https://github.com/yt-dlp/yt-dlp/releases/download/{version}");
    let sums = source.fetch(&format!("{base}/SHA2-256SUMS"), MAX_SUMS)?;
    let signature = source.fetch(&format!("{base}/SHA2-256SUMS.sig"), MAX_SUMS)?;
    security::verify_signature(&sums, &signature)?;
    let expected = security::expected_hash(&sums)?;
    let bytes = source.fetch(&format!("{base}/yt-dlp.exe"), MAX_EXE)?;
    if !security::hash_bytes(&bytes).eq_ignore_ascii_case(expected) {
        return Err("Hash do download não confere com o manifesto assinado oficial.".into());
    }
    let staging = tempfile::Builder::new().prefix("candidate-").tempdir_in(root).map_err(|e| e.to_string())?;
    for (name, bytes) in [("yt-dlp.exe", bytes.as_slice()), ("SHA2-256SUMS", sums.as_slice()), ("SHA2-256SUMS.sig", signature.as_slice())] {
        let mut file = File::create(staging.path().join(name)).map_err(|e| e.to_string())?;
        file.write_all(bytes).and_then(|_| file.sync_all()).map_err(|e| e.to_string())?;
    }
    let candidate = security::verify_cached(staging.path())?;
    probe(&candidate, version)?;
    let path = publish(staging, root, version, current.map(|runtime| runtime.version))?;
    Ok(Runtime { path, version })
}

fn reconcile(
    current: Option<Runtime>, latest: Result<Version, String>,
    install: impl FnOnce(Version) -> Result<Runtime, String>,
) -> Result<(Runtime, Option<String>), String> {
    let result = match latest {
        Ok(latest) if needs_update(latest, current.as_ref()) => install(latest).map(|runtime| (runtime, None)),
        Ok(latest) => {
            let runtime = current.ok_or("Nenhum yt-dlp verificado disponível.")?;
            let warning = (latest < runtime.version).then(|| format!(
                "A versão oficial anunciada ({latest}) é anterior à versão verificada {}. Nenhum downgrade foi feito.", runtime.version));
            return Ok((runtime, warning));
        }
        Err(error) => Err(error),
    };
    match result {
        Ok(selected) => Ok(selected),
        Err(error) => match current {
            Some(runtime) => {
                let warning = format!("Não foi possível atualizar o yt-dlp: {error}. Usando a versão verificada {} já disponível; alguns links podem falhar.", runtime.version);
                Ok((runtime, Some(warning)))
            }
            None => Err(format!("Nenhum yt-dlp verificado disponível. Atualização falhou: {error}. Verifique a conexão ou reinstale o YToMP3.")),
        },
    }
}

fn prepare_with(
    root: &Path, bundled: &Path, startup: bool,
    latest: impl FnOnce() -> Result<Version, String>,
    installer: impl FnOnce(Version, Option<&Runtime>) -> Result<Runtime, String>,
) -> Result<Prepared, String> {
    let lease = Lease::acquire(root, if startup { Duration::ZERO } else { LOCK_TIMEOUT })?;
    // Always consult /latest for each user download; no freshness marker suppresses checks.
    let latest = latest().and_then(|latest| {
        if bundled_metadata(bundled).is_ok_and(|baseline| latest < baseline) {
            return Err("A versão oficial anunciada é anterior à versão incluída; downgrade recusado.".into());
        }
        Ok(latest)
    });
    let (current, local_errors) = local_runtime(root, bundled);
    lease.check()?; // A failed smoke cleanup must not be hidden by verified-runtime fallback.
    let baseline = current.clone();
    let (runtime, warning) = reconcile(current, latest, |version| installer(version, baseline.as_ref()))
        .map_err(|error| if local_errors.is_empty() { error } else { format!("{error} {}", local_errors.join("; ")) })?;
    lease.check()?; // Includes failed installer probes before returning a usable Prepared.
    let mut warnings = local_errors;
    if let Some(warning) = warning { warnings.push(warning); }
    Ok(Prepared { runtime, warning: (!warnings.is_empty()).then(|| warnings.join("; ")), _lease: lease })
}

pub fn prepare(root: &Path, bundled: &Path, startup: bool) -> Result<Prepared, String> {
    let source = HttpSource::new();
    prepare_with(root, bundled, startup,
        || source.as_ref().map_err(Clone::clone).and_then(HttpSource::latest),
        |version, baseline| install(source.as_ref().map_err(Clone::clone)?, root, version, baseline))
}

pub fn quickjs_argument(path: &Path) -> Result<String, String> {
    security::verify_quickjs(path).map_err(|e| format!("QuickJS incluído inválido: {e}. Reinstale o YToMP3."))?;
    let mut command = std::process::Command::new(path);
    command.args(["-e", "console.log('YToMP3-QuickJS')"]);
    let output = process::run(&mut command, PROBE_TIMEOUT, 64 * 1024)?;
    if !output.status.success() || String::from_utf8_lossy(&output.stdout).trim() != "YToMP3-QuickJS" {
        return Err("O QuickJS incluído não iniciou corretamente. Reinstale o YToMP3.".into());
    }
    Ok(format!("quickjs:{}", path.to_string_lossy()))
}

pub fn run_download(command: &mut std::process::Command) -> Result<process::Output, String> {
    process::run(command, Duration::from_secs(30 * 60), 1024 * 1024)
}

#[cfg(test)]
mod tests;
#[cfg(all(test, windows))]
mod process_tests;
