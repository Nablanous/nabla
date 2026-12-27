# Rubric: 물리 연구 검증 (Physics Verification)

worker 의 산출물(유도·계산·시뮬레이션)을 아래 6개 항목으로 검증하라. 각 항목을 pass / fail 로 판정하고, fail 이면 근거를 한 줄로 쓴다. theorist 의 success_criteria 가 주어지면 그 항목들도 함께 판정하라.

| 항목 | 판정 기준 |
|------|-----------|
| **차원 분석 (dimensional analysis)** | 최종 식·중간 식의 차원이 SI 단위로 일관되는가? 더해지는 항들의 차원이 같고, 지수·로그·삼각 함수의 인자가 무차원인가? |
| **경계·극한 케이스 (boundary/limit)** | 변수를 0, ∞, 특수값으로 보낼 때 결과가 알려진 물리적 극한과 일치하는가? |
| **수치 검산 (numerical check)** | 대표값을 대입한 결과가 물리적으로 타당한 크기인가? 산술 오류·수렴 실패는 없는가? |
| **논리 비약 (logical gap)** | 유도의 각 단계가 이전 단계로부터 정당하게 도출되는가? 근거 없는 도약이나 순환 논증은 없는가? |
| **문헌 일관성 (literature consistency)** | 결과·주장이 literature_reviewer 의 survey·references 와 모순되지 않는가? 모순이 있다면 어느 쪽이 왜 맞는지 근거로 규명됐는가? |
| **재현성 (reproducibility)** | workspace 의 코드(experiment/ 등)를 직접 재실행하면 보고된 수치가 재현되는가? 코더의 보고를 증거로 삼지 말고 직접 돌려 확인하라. |

## 출력 규칙
- 6개 항목(+success_criteria) 중 하나라도 fail 이면 전체 verdict = "fail".
- fail 항목명을 failed_items 리스트에 담고, feedback 에 무엇을 어떻게 고쳐야 하는지 구체적으로 쓴다.
- 모두 pass 이면 verdict = "pass", failed_items = [].
