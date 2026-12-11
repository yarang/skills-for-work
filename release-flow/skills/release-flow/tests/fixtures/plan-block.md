# 릴리스 계획: skills-for-work

- 모드: existing     명세: inferred     기준 커밋: 1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d
- 판정: 차단 1 · 확인 못 함 2 · 경고 3

## 작업 분해
| 행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능 |
|---|---|---|---|---|

## 버전
| 행 | 단위 | 종류 | 현재 → 제안 | 수준 | 근거 | 태그 / CHANGELOG |
|---|---|---|---|---|---|---|

## 정합성 검사
| 불변식 | 결과 | 대상 | 내용 |
|---|---|---|---|
| 제공자 먼저 | 차단 | shared, work-standards | shared → work-standards → shared |
| 소비자 범위 | 통과 | shared→work-standards | 범위 안 |
| 소비자 범위 | 통과 | work-standards→shared | 범위 안 |
| 버전 정본 한 곳 | 통과 | — | 미러 없음 |
| 한 커밋 한 단위 | 경고 | — | commit_scope에 {id}가 없습니다: 'chore' |
| 변경 후 버전 그대로 | 확인 못 함 | shared | baseline 시점의 버전을 읽을 수 없어 비교하지 못했습니다 |

## 불일치 (추정값 ≠ 저작값)
| 단위 | 필드 | 저작값 | 추정값 |
|---|---|---|---|
| shared | version.current | 0.0.9 | 0.2.2 |

## 변경 없음
- docs: baseline 이후 변경 없음

## 열린 질문
- 전체: release-flow.toml이 없어 스캔 추정으로 계획했습니다
- nob: nob에 baseline이 없어 변경을 비교할 수 없습니다
