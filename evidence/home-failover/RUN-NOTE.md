# 집 Wi-Fi VPN 단절 전환 시험 — 제출용 실행 요약

- 판정: **PASS** (콘솔 문구가 아니라 RESULT.json 원본을 직접 검산함)
- 회차: `lab-6421a27411acc4d2`
- 시험 시각: 2026-12-11 17:33:00 ~ 17:34:01 UTC (2026-12-12 02:33:00 ~ 02:34:01 KST)
- 키트: JY-VPN-Lab.zip, SHA-256 `023cb3c3af555b23946cea1d6dcd0351efcd48e0bd851a2dd4eebe138c9d6dca` (일치 확인)

## 장비와 역할
| 장비 | 역할 |
|---|---|
| Windows 노트북 | 송신기. 기존 OpenVPN Connect 프로필로 학교 VPN 연결·해제 |
| 학교 Solid Cloud VPC collector-1 / collector-2 | 주 경로 (기존 수집기 2대) |
| MacBook (같은 집 Wi-Fi) | 보조 수집기 + SQLite 저장소 |

키트와 RESULT.json에는 보조 장비가 'research PC'(화면에는 '연구실 PC')로 표기돼 있다. 원래 표기를 그대로 두었고, 이번 시험에서 실제 보조 장비는 MacBook이었다. RESULT.json의 `scope` 문구("a separate LAN PC")도 키트 원문 그대로다.

## 단계별 결과 (RESULT.json 기준, 시각은 UTC)
| 단계 | 시각 | 결과 |
|---|---|---|
| [1] VPN OFF, 맥 HTTPS·빈 DB 확인 | — | 통과 (실패 시 중단되는 검사) |
| [2] VPN ON, 학교 TCP | 17:33 | collector-1/2 = [true, true] |
| [2] 학교 정상(baseline) 이벤트 | 17:33:00.045 | ACK = true (같은 ID) |
| [3] VPN OFF 직후 학교 TCP | 17:33:31.560 | [false, false] |
| [3] 새 이벤트 5건 전송 | 17:33:31.639 ~ 17:33:34.043 | 5/5 ack_lab = true |
| [3] 첫 이벤트 시도 횟수 | — | attempts = 3 (학교 2곳 실패 → 맥 승인). 이후 4건은 각 1 |
| [3] 맥 SQLite 조회 | 17:33:34.078 | 이번 회차 ID 5개, 송신 ID 집합과 완전 일치 (5/5) |
| [3] 맥 DB 확인 직후 학교 TCP | — | [false, false] |
| [4] VPN 재연결 후 학교 TCP | — | [true, true] |
| [4] 학교 복구(recovery) 이벤트 | 17:34:01.568 | ACK = true. 학교 복구 확인 |

- 고유 이벤트 ID 5개. baseline·recovery ID는 맥 DB 목록에 없다(학교에만 기록).
- 맥에서 lab-proof.json 원본은 받지 않았으므로 ZIP에 넣지 않았다. 맥 DB 조회 결과는 RESULT.json의 `lab_db_before_reconnect`(source: "research PC SQLite")에 들어 있다.

## 유의 사항
- 시험용 송신기는 학교와 맥의 인증 토큰·TLS 설정을 목적지별로 선택한다. 02:33 시험 당시의 서비스 코드와 시험용 서비스 코드는 같으며, 송신기의 재시도·쿨다운 동작도 같다. 비교 대상은 app/sender.py와 tools/home-failover/app/sender.py다.
- **학교 저장소에 남은 데이터:** 합성 이벤트 2건(session = 회차-baseline / 회차-recovery, action=test, result=ok)이 collector-1을 거쳐 학교 저장소에 영구 기록됐다.

## 실제로 한 작업
- **학생:** 계획 검토와 진행 승인, 맥에서 키트 압축 해제와 서버 실행(IPv4 입력), 학교 VPN 연결·해제, PowerShell에서 lab.py 실행과 단계별 Enter 입력, 화면 캡처 4장.
- **Claude:** 키트·로컬 환경 점검, 명령 안내, 결과 JSON 검산과 캡처 마스킹을 맡았다. 이번 회차의 시험 명령과 VPN 전환은 학생이 직접 실행했다.

캡처에서는 사용자 경로·VPN 주소·계정 표시를 가렸다.
