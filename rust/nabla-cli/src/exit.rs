//! 종료 코드 — `nabla run` · `nabla resume` 의 공개 계약(AGENTS.md 불변식 6, D411). rocket-designer 는 0 이 아니면 실패로 읽는다.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Exit {
    /// 완주했고 검증 미해결이 없다
    Ok,
    /// 실패 · 중지 · 감독자 루프의 미해결 · 실행 중 서버와 끊김
    Failed,
    /// 실행 전 차단(사용법 · 검증 · 폴더 · 서버에 닿지 않음)
    Usage,
    /// 검증 미통과(`verification_failed`, D410 · D411)
    VerificationFailed,
    /// Ctrl-C 두 번(즉시 종료)
    Interrupted,
}

impl Exit {
    pub fn code(self) -> u8 {
        match self {
            Exit::Ok => 0,
            Exit::Failed => 1,
            Exit::Usage => 2,
            Exit::VerificationFailed => 3,
            Exit::Interrupted => 130,
        }
    }
}

impl From<Exit> for std::process::ExitCode {
    fn from(exit: Exit) -> Self {
        std::process::ExitCode::from(exit.code())
    }
}
