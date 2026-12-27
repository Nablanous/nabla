//! Nostr 열쇠의 꼴(D589) — `backend/nostr_codec.py` 의 Rust 판. NIP-01 의 secp256k1 열쇠(BIP-340 x 전용 공개 키 · Schnorr 서명),
//! NIP-19 의 bech32 글(`npub` · `nsec`, bech32m 이 아니다), NIP-49 의 암호 백업(`ncryptsec`: NFKC 암호 → scrypt(salt 16, r 8, p 1, 2^LOG_N)
//! → XChaCha20-Poly1305, 연관 데이터는 열쇠 보안 바이트 하나).
//!
//! 비밀(32바이트 열쇠 · 암호 · scrypt 열쇠)은 `Zeroizing` 으로 쥐어 떨어뜨릴 때 지운다. bech32 의 중간 버퍼(5비트 낱말 · 체크섬 입력 ·
//! 글)도 비밀을 되살릴 수 있으므로 모두 `Zeroizing` 이고, 자라면서 옛 버퍼를 지우지 않고 버리지 않게 처음부터 다 들어갈 크기로 잡는다. 대소문자
//! 판정도 글을 복사하지 않고 바이트로 잰다. 오류 문장은 고정이라 입력 값을 싣지 않는다.

use chacha20poly1305::aead::{Aead, KeyInit, Payload};
use chacha20poly1305::{XChaCha20Poly1305, XNonce};
use k256::schnorr::{Signature, SigningKey, VerifyingKey};
use unicode_normalization::UnicodeNormalization;
use zeroize::Zeroizing;

pub const MAX_BECH32_LENGTH: usize = 5000;
pub const HRP_PUBLIC: &str = "npub";
pub const HRP_SECRET: &str = "nsec";
pub const HRP_ENCRYPTED: &str = "ncryptsec";
pub const NIP49_VERSION: u8 = 0x02;
pub const MIN_LOG_N: u8 = 1;
pub const MAX_LOG_N: u8 = 20;
const SCRYPT_R: u32 = 8;
const SCRYPT_P: u32 = 1;
const SALT_BYTES: usize = 16;
const NONCE_BYTES: usize = 24;
const ENCRYPTED_BYTES: usize = 91;
const CHARSET: &[u8; 32] = b"qpzry9x8gf2tvdw0s3jn54khce6mua7l";
const GENERATORS: [u32; 5] = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3];

#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
pub enum CodecError {
    #[error("That isn't a valid Nostr key")]
    BadText,
    #[error("That isn't a valid Nostr secret key")]
    BadSecret,
    #[error("That isn't a valid encrypted Nostr key backup")]
    BadBackup,
    #[error("The passphrase does not open this backup")]
    BadPassphrase,
    #[error("This backup asks for more memory than Nabla allows to open it")]
    TooStrong,
}

fn polymod(values: &[u8]) -> u32 {
    let mut checksum: u32 = 1;
    for v in values {
        let top = checksum >> 25;
        checksum = ((checksum & 0x1FF_FFFF) << 5) ^ u32::from(*v);
        for (bit, g) in GENERATORS.iter().enumerate() {
            if (top >> bit) & 1 == 1 {
                checksum ^= g;
            }
        }
    }
    checksum
}

/// 체크섬 입력 — 접두사를 편 것 뒤에 낱말(과 체크섬 자리)이 붙는다. 낱말이 비밀일 수 있어 처음부터 `extra` 만큼 더 잡은 `Zeroizing` 이다.
fn expand(hrp: &str, extra: usize) -> Zeroizing<Vec<u8>> {
    let mut out = Zeroizing::new(Vec::with_capacity(2 * hrp.len() + 1 + extra));
    out.extend(hrp.bytes().map(|c| c >> 5));
    out.push(0);
    out.extend(hrp.bytes().map(|c| c & 31));
    out
}

/// 비트 묶음 바꾸기(8 ↔ 5). 결과는 체크섬 여섯 낱말까지 더 들어갈 크기로 잡은 `Zeroizing` 이다 — 자라며 옛 버퍼를 남기지 않는다.
fn regroup(data: &[u8], from: u32, to: u32, pad: bool) -> Result<Zeroizing<Vec<u8>>, CodecError> {
    let (mut acc, mut bits) = (0u32, 0u32);
    let limit = (1u32 << to) - 1;
    let mut out = Zeroizing::new(Vec::with_capacity(data.len() * from as usize / to as usize + 8));
    for v in data {
        let v = u32::from(*v);
        if v >> from != 0 {
            return Err(CodecError::BadText);
        }
        acc = (acc << from) | v;
        bits += from;
        while bits >= to {
            bits -= to;
            out.push(((acc >> bits) & limit) as u8);
        }
        acc &= (1 << bits) - 1;
    }
    if pad {
        if bits > 0 {
            out.push(((acc << (to - bits)) & limit) as u8);
        }
    } else if bits >= from || ((acc << (to - bits)) & limit) != 0 {
        return Err(CodecError::BadText);
    }
    Ok(out)
}

/// `payload` 를 접두사 `hrp` 의 bech32 글로(소문자) — 글과 중간 버퍼가 모두 `Zeroizing` 이다(비밀 열쇠의 `nsec` 이 이 길을 지난다).
fn encode_zeroizing(hrp: &str, payload: &[u8]) -> Result<Zeroizing<String>, CodecError> {
    let mut words = regroup(payload, 8, 5, true)?;
    let mut values = expand(hrp, words.len() + 6);
    values.extend_from_slice(&words);
    values.extend([0u8; 6]);
    let check = polymod(&values) ^ 1;
    words.extend((0..6).map(|i| ((check >> (5 * (5 - i))) & 31) as u8));
    let mut text = Zeroizing::new(String::with_capacity(hrp.len() + 1 + words.len()));
    text.push_str(hrp);
    text.push('1');
    for w in words.iter() {
        text.push(CHARSET[*w as usize] as char);
    }
    if text.len() > MAX_BECH32_LENGTH {
        return Err(CodecError::BadText);
    }
    Ok(text)
}

/// `payload` 를 접두사 `hrp` 의 bech32 글로(소문자). 공개되는 글(`npub` · `ncryptsec`)의 길이다 — 비밀 열쇠는 `nsec_encode` 를 쓴다.
pub fn bech32_encode(hrp: &str, payload: &[u8]) -> Result<String, CodecError> {
    let mut text = encode_zeroizing(hrp, payload)?;
    Ok(std::mem::take(&mut *text))
}

/// bech32 글 → (접두사, 바이트). 대소문자 섞임 · 길이 · 글자 · 체크섬(bech32m 은 틀린 체크섬)을 잰다. 글을 소문자로 복사하지 않는다 — 낱말은
/// 바이트마다 접어 읽고, 바이트는 `Zeroizing` 으로 돌려준다.
pub fn bech32_decode(text: &str) -> Result<(String, Zeroizing<Vec<u8>>), CodecError> {
    let candidate = text.trim();
    if candidate.is_empty() || candidate.len() > MAX_BECH32_LENGTH || candidate.bytes().any(|b| !(33..=126).contains(&b)) {
        return Err(CodecError::BadText);
    }
    if candidate.bytes().any(|b| b.is_ascii_lowercase()) && candidate.bytes().any(|b| b.is_ascii_uppercase()) {
        return Err(CodecError::BadText);
    }
    let cut = candidate.rfind('1').ok_or(CodecError::BadText)?;
    if cut < 1 || cut + 7 > candidate.len() {
        return Err(CodecError::BadText);
    }
    let (hrp, rest) = (candidate[..cut].to_ascii_lowercase(), &candidate.as_bytes()[cut + 1..]);
    let mut words = Zeroizing::new(Vec::with_capacity(rest.len()));
    for c in rest {
        let lower = c.to_ascii_lowercase();
        words.push(CHARSET.iter().position(|x| *x == lower).ok_or(CodecError::BadText)? as u8);
    }
    let mut values = expand(&hrp, words.len());
    values.extend_from_slice(&words);
    if polymod(&values) != 1 {
        return Err(CodecError::BadText);
    }
    let bytes = regroup(&words[..words.len() - 6], 5, 8, false)?;
    Ok((hrp, bytes))
}

fn decode_as(text: &str, hrp: &str, size: usize, err: CodecError) -> Result<Zeroizing<Vec<u8>>, CodecError> {
    let (found, payload) = bech32_decode(text).map_err(|_| err)?;
    if found != hrp || payload.len() != size {
        return Err(err);
    }
    Ok(payload)
}

fn signing_key(secret: &[u8]) -> Result<SigningKey, CodecError> {
    if secret.len() != 32 {
        return Err(CodecError::BadSecret);
    }
    SigningKey::from_bytes(secret).map_err(|_| CodecError::BadSecret)
}

/// OS 난수의 새 비밀 열쇠 32바이트 — 곡선이 받지 않는 값이면 다시 뽑는다.
pub fn new_secret() -> Zeroizing<[u8; 32]> {
    loop {
        let mut candidate = Zeroizing::new([0u8; 32]);
        getrandom::getrandom(candidate.as_mut()).expect("the OS random source is available");
        if signing_key(candidate.as_ref()).is_ok() {
            return candidate;
        }
    }
}

/// 비밀 열쇠 → BIP-340 x 전용 공개 키 32바이트.
pub fn public_key(secret: &[u8]) -> Result<[u8; 32], CodecError> {
    Ok(signing_key(secret)?.verifying_key().to_bytes().into())
}

pub fn npub_encode(pubkey: &[u8; 32]) -> String {
    bech32_encode(HRP_PUBLIC, pubkey).expect("32 bytes always encode")
}

pub fn npub_decode(text: &str) -> Result<[u8; 32], CodecError> {
    let bytes = decode_as(text, HRP_PUBLIC, 32, CodecError::BadText)?;
    Ok(<[u8; 32]>::try_from(bytes.as_slice()).expect("decode_as checked the size"))
}

pub fn nsec_encode(secret: &[u8]) -> Result<Zeroizing<String>, CodecError> {
    signing_key(secret)?;
    encode_zeroizing(HRP_SECRET, secret)
}

pub fn nsec_decode(text: &str) -> Result<Zeroizing<Vec<u8>>, CodecError> {
    let secret = decode_as(text, HRP_SECRET, 32, CodecError::BadSecret)?;
    signing_key(&secret)?;
    Ok(secret)
}

/// BIP-340 Schnorr 서명(메시지 그대로, 보조 난수 32바이트). Nostr 이벤트는 id(32바이트 sha256)에 서명한다.
pub fn sign(secret: &[u8], message: &[u8], aux_rand: &[u8; 32]) -> Result<[u8; 64], CodecError> {
    let sig = signing_key(secret)?.sign_raw(message, aux_rand).map_err(|_| CodecError::BadSecret)?;
    Ok(sig.to_bytes())
}

/// 새 보조 난수로 서명한다.
pub fn sign_random(secret: &[u8], message: &[u8]) -> Result<[u8; 64], CodecError> {
    let mut aux = Zeroizing::new([0u8; 32]);
    getrandom::getrandom(aux.as_mut()).expect("the OS random source is available");
    sign(secret, message, &aux)
}

pub fn verify(pubkey: &[u8; 32], message: &[u8], signature: &[u8; 64]) -> bool {
    let (Ok(key), Ok(sig)) = (VerifyingKey::from_bytes(pubkey), Signature::try_from(signature.as_slice())) else { return false };
    key.verify_raw(message, &sig).is_ok()
}

fn normalized(passphrase: &str) -> Result<Zeroizing<Vec<u8>>, CodecError> {
    if passphrase.is_empty() {
        return Err(CodecError::BadPassphrase);
    }
    Ok(Zeroizing::new(passphrase.nfkc().collect::<String>().into_bytes()))
}

fn derive(password: &[u8], salt: &[u8], log_n: u8) -> Result<Zeroizing<[u8; 32]>, CodecError> {
    let params = scrypt::Params::new(log_n, SCRYPT_R, SCRYPT_P, 32).map_err(|_| CodecError::BadBackup)?;
    let mut key = Zeroizing::new([0u8; 32]);
    scrypt::scrypt(password, salt, &params, key.as_mut()).map_err(|_| CodecError::BadBackup)?;
    Ok(key)
}

/// 비밀 열쇠를 NIP-49 `ncryptsec` 글로 싼다. 같은 입력이어도 salt · nonce 가 늘 새로워 글이 다르다.
pub fn encrypt_secret(secret: &[u8], passphrase: &str, log_n: u8, key_security: u8) -> Result<String, CodecError> {
    signing_key(secret)?;
    if !(MIN_LOG_N..=MAX_LOG_N).contains(&log_n) || key_security > 2 {
        return Err(CodecError::BadBackup);
    }
    let mut salt = [0u8; SALT_BYTES];
    let mut nonce = [0u8; NONCE_BYTES];
    getrandom::getrandom(&mut salt).expect("the OS random source is available");
    getrandom::getrandom(&mut nonce).expect("the OS random source is available");
    let key = derive(&normalized(passphrase)?, &salt, log_n)?;
    let cipher = XChaCha20Poly1305::new(key.as_ref().into());
    let sealed =
        cipher.encrypt(XNonce::from_slice(&nonce), Payload { msg: secret, aad: &[key_security] }).map_err(|_| CodecError::BadBackup)?;
    let mut payload = vec![NIP49_VERSION, log_n];
    payload.extend_from_slice(&salt);
    payload.extend_from_slice(&nonce);
    payload.push(key_security);
    payload.extend_from_slice(&sealed);
    if payload.len() != ENCRYPTED_BYTES {
        return Err(CodecError::BadBackup);
    }
    bech32_encode(HRP_ENCRYPTED, &payload)
}

/// 백업 글의 LOG_N — 풀기 전에 메모리 몫을 잰다(암호가 필요 없다).
pub fn backup_log_n(text: &str) -> Result<u8, CodecError> {
    Ok(decode_as(text, HRP_ENCRYPTED, ENCRYPTED_BYTES, CodecError::BadBackup)?[1])
}

/// `ncryptsec` 글 → (비밀 열쇠, 열쇠 보안 바이트). 암호가 틀렸거나 암호문이 바뀌었으면 `BadPassphrase`.
pub fn decrypt_secret(text: &str, passphrase: &str) -> Result<(Zeroizing<Vec<u8>>, u8), CodecError> {
    let payload = decode_as(text, HRP_ENCRYPTED, ENCRYPTED_BYTES, CodecError::BadBackup)?;
    if payload[0] != NIP49_VERSION {
        return Err(CodecError::BadBackup);
    }
    let log_n = payload[1];
    if log_n < MIN_LOG_N {
        return Err(CodecError::BadBackup);
    }
    if log_n > MAX_LOG_N {
        return Err(CodecError::TooStrong);
    }
    let (salt, nonce, security, sealed) = (&payload[2..18], &payload[18..42], payload[42], &payload[43..]);
    if security > 2 {
        return Err(CodecError::BadBackup);
    }
    let key = derive(&normalized(passphrase)?, salt, log_n)?;
    let cipher = XChaCha20Poly1305::new(key.as_ref().into());
    let secret = Zeroizing::new(
        cipher.decrypt(XNonce::from_slice(nonce), Payload { msg: sealed, aad: &[security] }).map_err(|_| CodecError::BadPassphrase)?,
    );
    signing_key(&secret).map_err(|_| CodecError::BadBackup)?;
    Ok((secret, security))
}

#[cfg(test)]
mod tests {
    use super::super::nostr_vectors::{BACKUPS, KEYS};
    use super::*;
    use sha2::{Digest, Sha256};

    fn hex32(text: &str) -> [u8; 32] {
        hex::decode(text).unwrap().try_into().unwrap()
    }

    #[test]
    fn bip340_vectors_sign_and_verify() {
        // BIP-340 test-vectors.csv 0 번과 1 번 — 명세의 공개 벡터다
        let cases = [
            (
                "0000000000000000000000000000000000000000000000000000000000000003", // gitleaks:allow BIP-340 public test vector 0
                "f9308a019258c31049344f85f89d5229b531c845836f99b08601f113bce036f9",
                "0000000000000000000000000000000000000000000000000000000000000000",
                "0000000000000000000000000000000000000000000000000000000000000000",
                "e907831f80848d1069a5371b402410364bdf1c5f8307b0084c55f1ce2dca821525f66a4a85ea8b71e482a74f382d2ce5ebeee8fdb2172f477df4900d310536c0",
            ),
            (
                "b7e151628aed2a6abf7158809cf4f3c762e7160f38b4da56a784d9045190cfef", // gitleaks:allow BIP-340 public test vector 1
                "dff1d77f2a671c5f36183726db2341be58feae1da2deced843240f7b502ba659",
                "0000000000000000000000000000000000000000000000000000000000000001",
                "243f6a8885a308d313198a2e03707344a4093822299f31d0082efa98ec4e6c89",
                "6896bd60eeae296db48a229ff71dfe071bde413e6d43f917dc8dcf8c78de33418906d11ac976abccb20b091292bff4ea897efcb639ea871cfa95f6de339e4b0a",
            ),
        ];
        for (sk, pk, aux, msg, sig) in cases {
            let sk = hex::decode(sk).unwrap();
            assert_eq!(hex::encode(public_key(&sk).unwrap()), pk);
            let signature = sign(&sk, &hex::decode(msg).unwrap(), &hex32(aux)).unwrap();
            assert_eq!(hex::encode(signature), sig);
            assert!(verify(&hex32(pk), &hex::decode(msg).unwrap(), &signature));
            let mut forged = signature;
            forged[63] ^= 1;
            assert!(!verify(&hex32(pk), &hex::decode(msg).unwrap(), &forged));
        }
    }

    #[test]
    fn keys_encode_exactly_like_the_python_codec() {
        for key in &KEYS {
            let sk = hex::decode(key.secret_hex).unwrap();
            let pk = public_key(&sk).unwrap();
            assert_eq!(hex::encode(pk), key.public_hex);
            assert_eq!(npub_encode(&pk), key.npub);
            let nsec = nsec_encode(&sk).unwrap();
            assert_eq!(hex::encode(Sha256::digest(nsec.as_bytes())), key.nsec_sha256, "the same nsec text as the Python codec");
            assert_eq!(nsec_decode(&nsec).unwrap().as_slice(), sk.as_slice());
            assert_eq!(npub_decode(&key.npub.to_uppercase()).unwrap(), pk, "upper case reads too");
        }
    }

    #[test]
    fn python_backups_and_the_spec_vector_open() {
        for b in &BACKUPS {
            let text = bech32_encode(HRP_ENCRYPTED, &hex::decode(b.payload_hex).unwrap()).unwrap();
            assert_eq!(hex::encode(Sha256::digest(text.as_bytes())), b.text_sha256, "the same ncryptsec text as the Python codec");
            let (secret, security) = decrypt_secret(&text, b.passphrase).unwrap();
            assert_eq!(hex::encode(secret.as_slice()), b.secret_hex);
            assert_eq!(security, b.key_security);
            assert_eq!(backup_log_n(&text).unwrap(), b.log_n);
            assert_eq!(decrypt_secret(&text, "wrong").unwrap_err(), CodecError::BadPassphrase);
        }
    }

    #[test]
    fn a_new_backup_round_trips_and_differs_every_time() {
        let secret = new_secret();
        let a = encrypt_secret(secret.as_ref(), "pass ﬁ", 4, 1).unwrap();
        let b = encrypt_secret(secret.as_ref(), "pass ﬁ", 4, 1).unwrap();
        assert_ne!(a, b, "salt and nonce are fresh");
        let (opened, security) = decrypt_secret(&a, "pass fi").unwrap();
        assert_eq!(opened.as_slice(), secret.as_ref(), "the passphrase is NFKC-normalized on both sides");
        assert_eq!(security, 1);
        assert_eq!(encrypt_secret(secret.as_ref(), "x", 21, 0).unwrap_err(), CodecError::BadBackup);
    }

    #[test]
    fn malformed_text_is_refused_with_fixed_messages() {
        assert_eq!(bech32_decode("npub1MixedCase").unwrap_err(), CodecError::BadText);
        let nsec = nsec_encode(&hex::decode(KEYS[0].secret_hex).unwrap()).unwrap();
        assert_eq!(npub_decode(&nsec).unwrap_err(), CodecError::BadText, "a secret key text is not a public key");
        assert_eq!(nsec_decode("not a key").unwrap_err(), CodecError::BadSecret);
        assert_eq!(public_key(&[0u8; 32]).unwrap_err(), CodecError::BadSecret, "zero is not a valid secret");
        assert_eq!(decrypt_secret("ncryptsec1qq", "x").unwrap_err(), CodecError::BadBackup);
    }
}
