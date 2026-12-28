use pgp::composed::{Deserializable, DetachedSignature, SignedPublicKey};
use sha2::{Digest, Sha256};
use std::{fs::{self, File}, io::{Read, Seek, SeekFrom}, path::{Path, PathBuf}};

const KEY: &[u8] = include_bytes!("yt-dlp-public.key");

pub(super) fn verify_signature(sums: &[u8], signature: &[u8]) -> Result<(), String> {
    let (key, _) = SignedPublicKey::from_armor_single(KEY).map_err(|e| e.to_string())?;
    let signature = DetachedSignature::from_bytes(signature).map_err(|e| e.to_string())?;
    if signature.verify(&key, sums).is_ok() { return Ok(()); }
    for subkey in &key.public_subkeys {
        if subkey.verify_bindings(&key.primary_key).is_ok() && signature.verify(subkey, sums).is_ok() {
            return Ok(());
        }
    }
    Err("Assinatura oficial do yt-dlp inválida.".into())
}

pub(super) fn expected_hash(sums: &[u8]) -> Result<&str, String> {
    let text = std::str::from_utf8(sums).map_err(|e| e.to_string())?;
    let hashes: Vec<_> = text.lines().filter_map(|line| {
        let (hash, name) = line.split_once(char::is_whitespace)?;
        (name.trim().trim_start_matches('*') == "yt-dlp.exe").then_some(hash)
    }).collect();
    if hashes.len() != 1 || hashes[0].len() != 64 || !hashes[0].bytes().all(|c| c.is_ascii_hexdigit()) {
        return Err("Checksum oficial do yt-dlp ausente, ambíguo ou inválido.".into());
    }
    Ok(hashes[0])
}

pub(super) fn hash_bytes(bytes: &[u8]) -> String { format!("{:x}", Sha256::digest(bytes)) }

fn windows_x64(file: &mut File, length: u64) -> Result<(), String> {
    let mut header = [0u8; 64];
    file.read_exact(&mut header).map_err(|e| e.to_string())?;
    if &header[..2] != b"MZ" { return Err("O componente não é um executável Windows.".into()); }
    let offset = u32::from_le_bytes(header[0x3c..0x40].try_into().unwrap()) as u64;
    if offset < 64 || offset.saturating_add(6) > length {
        return Err("Cabeçalho PE do componente inválido.".into());
    }
    file.seek(SeekFrom::Start(offset)).map_err(|e| e.to_string())?;
    let mut pe = [0u8; 6]; file.read_exact(&mut pe).map_err(|e| e.to_string())?;
    if &pe[..4] != b"PE\0\0" || u16::from_le_bytes([pe[4], pe[5]]) != 0x8664 {
        return Err("O componente não é Windows x64.".into());
    }
    Ok(())
}

pub(super) fn verify_executable(path: &Path, expected: &str) -> Result<(), String> {
    let metadata = fs::symlink_metadata(path).map_err(|e| e.to_string())?;
    if !metadata.file_type().is_file() || metadata.len() < 70 || metadata.len() > super::MAX_EXE {
        return Err("Executável ausente, grande demais ou inválido.".into());
    }
    let mut file = File::open(path).map_err(|e| e.to_string())?;
    windows_x64(&mut file, metadata.len())?;
    file.rewind().map_err(|e| e.to_string())?;
    let mut hasher = Sha256::new();
    let mut limited = file.take(super::MAX_EXE + 1);
    let mut total = 0u64;
    let mut buffer = [0u8; 64 * 1024];
    loop {
        let size = limited.read(&mut buffer).map_err(|e| e.to_string())?;
        if size == 0 { break; }
        total += size as u64;
        hasher.update(&buffer[..size]);
    }
    if total > super::MAX_EXE || !format!("{:x}", hasher.finalize()).eq_ignore_ascii_case(expected) {
        return Err("Hash do executável não confere com o manifesto verificado.".into());
    }
    Ok(())
}

pub(super) fn verify_cached(dir: &Path) -> Result<PathBuf, String> {
    let sums = super::read_small(&dir.join("SHA2-256SUMS"), super::MAX_SUMS)?;
    let signature = super::read_small(&dir.join("SHA2-256SUMS.sig"), super::MAX_SUMS)?;
    verify_signature(&sums, &signature)?;
    let path = dir.join("yt-dlp.exe");
    verify_executable(&path, expected_hash(&sums)?)?;
    Ok(path)
}

/// QuickJS-NG 0.16.2 Windows x64, pinned by the reviewed Tanzaku release manifest.
/// It is bundled by CI, not fetched or auto-updated at application runtime.
pub(crate) fn verify_quickjs(path: &Path) -> Result<(), String> {
    const QUICKJS_SHA256: &str = "7b27412de844403545bd151fbe49191b4d5b91a9e15b5db7c863fea54639a82b";
    verify_executable(path, QUICKJS_SHA256)
}
