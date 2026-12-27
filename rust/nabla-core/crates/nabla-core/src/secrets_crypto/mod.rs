//! 비밀을 다루는 두 자리 — 앱 비밀의 OS 키링 칸(`app_secrets`, D500)과 에이전트 신원의 Nostr 열쇠(`nostr`, D589).
//! 둘 다 파이썬 판과 같은 바이트를 낸다: 키링의 열쇠 이름 · 조각 꼴, bech32 · NIP-49 의 글.

pub mod app_secrets;
pub mod nostr;
#[cfg(test)]
mod nostr_vectors;

pub use app_secrets::{AppSecrets, MemoryKeyring, OsKeyring, SecretBackend, SecretError};
