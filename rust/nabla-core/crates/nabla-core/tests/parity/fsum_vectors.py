"""`math.fsum` 의 비트 동등 벡터 — Rust 의 `usage_ledger::pyval::fsum`(긴 누산기, 독립 구현)이 파이썬과 같은 비트를 내는지 잰다(`fsum_vectors.json`).

레포 뿌리에서 돌린다(파이썬 3.12, 백엔드 import 없음):

    python rust/nabla-core/crates/nabla-core/tests/parity/fsum_vectors.py

입력은 두 판이 똑같이 짓는다 — splitmix64 수열에서 경우마다 1 ~ 16 개의 값을 고른다. 값의 종류는 여섯이다: 1 근처(2^±40)의 비슷한 크기,
넓은 범위(2^-1000 ~ 2^950), 앞 값의 부호 반대(정확한 상쇄), 앞 값의 2^-53 배(반 ulp 근처의 동률), 비정규 수, 그리고 다시 1 근처. 합이 넘치지
않게 지수 칸을 1973 아래로 둔다(16 개를 더해도 2^955 를 넘지 않는다). 파일에는 파이썬이 낸 합의 비트(16진)만 적는다 — Rust 시험이 같은 수열로
입력을 다시 짓고 자기 합과 맞댄다(`fsum_matches_python_bit_for_bit`).
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGET = HERE / "fsum_vectors.json"
SEED = 0x5EED_F5A1
CASES = 1000
MASK = (1 << 64) - 1
FRAC = (1 << 52) - 1
TINY = 2.0 ** -53


class Rng:
    """splitmix64 — Rust 시험의 `SplitMix` 와 같은 수열."""

    def __init__(self, seed: int) -> None:
        self.state = seed

    def next(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
        return z ^ (z >> 31)


def from_bits(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def to_bits(value: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", value))[0]


def value(rng: Rng, previous: list[float]) -> float:
    mode = rng.next() % 6
    if mode == 2 and previous:
        return -previous[rng.next() % len(previous)]
    if mode == 3 and previous:
        return previous[rng.next() % len(previous)] * TINY
    r = rng.next()
    if mode == 4:
        exp = 0
    elif mode == 1:
        exp = 23 + rng.next() % 1951
    else:
        exp = 983 + rng.next() % 81
    return from_bits(((r >> 63) << 63) | (exp << 52) | (r & FRAC))


def main() -> None:
    rng = Rng(SEED)
    sums = []
    for _ in range(CASES):
        values: list[float] = []
        for _ in range(1 + rng.next() % 16):
            values.append(value(rng, values))
        sums.append(f"{to_bits(math.fsum(values)):016x}")
    doc = {"seed": SEED, "cases": CASES, "sums": sums}
    TARGET.write_text(json.dumps(doc, indent=0) + "\n", encoding="utf-8", newline="\n")
    print(f"{CASES} sums -> {TARGET}")


if __name__ == "__main__":
    main()
