"""Decision API 공급자와 고정 주소, 키 이름, 최대 입력 단가."""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    slot: str
    endpoint: str
    docs: str
    window: int
    # 입력 백만 토큰당 밀리달러 상한. 출력 과금과 요청당 수수료가 없는 행만 싣는다.
    rate: int
    wire: Literal["openai", "named", "google"] = "named"

    def cost(self, tokens: int) -> int:
        return (tokens * self.rate + 999_999) // 1_000_000


# OpenAI 는 캐시 쓰기를 끄고 긴 문맥 단가에 지역 처리 등의 할증 여유 25%를 둔다.
PROVIDERS = {
    "openai": Provider("OpenAI", "gpt-6-luna", "OPENAI_API_KEY", "https://api.openai.com/v1/decisions",
                       "https://platform.openai.com/api-keys", 1_050_000, 250, "openai"),
    "perplexity": Provider("Perplexity", "pplx-decider-v1.3", "PERPLEXITY_API_KEY", "https://api.perplexity.ai/v1/decisions",
                           "https://docs.perplexity.ai/docs/decisions/decisions", 262_144, 20),
    "typesafe": Provider("TypeSafe", "jev-1.16.0", "TYPESAFE_API_KEY", "https://api.typesafe.ai/v1/systemone",
                         "https://console.typesafe.ai", 65_536, 42),
    "liquid": Provider("Liquid AI", "d1.3", "LIQUID_API_KEY", "https://api.liquid.ai/decisions/v1/systemone",
                       "https://console.liquid.ai", 65_536, 20),
    "google": Provider("Google", "gemini-decision-2", "GEMINI_API_KEY",
                       "https://generativelanguage.googleapis.com/v1beta/decisions",
                       "https://aistudio.google.com/apikey", 262_144, 100, "google"),
}
KEYRING_ONLY = frozenset(p.slot for p in PROVIDERS.values() if p.slot not in {"OPENAI_API_KEY", "GEMINI_API_KEY"})
