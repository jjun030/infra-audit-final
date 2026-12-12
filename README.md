# 감사 로그 인프라 기말과제

**최종보고서**　[PDF 열기](docs/REPORT.pdf) · [Markdown 원본](docs/REPORT.md)  
**서비스 시연**　[운영 콘솔 시연 · 한국어 설명 자막 · 1분 27초](evidence/local/console/console-demo.mp4) · [학교 수집기 장애 전환 실측 · 61초](evidence/school/27_demo_failover.mp4)  
[채점 기준별 보고서 쪽수·증빙 보기](docs/REQUIREMENTS-CHECK.md)

32222197 서준영 · 컴퓨터공학과

프로젝트 저장소: https://github.com/jjun030/infra-audit-final

개발팀의 AI 코딩 도구가 어떤 작업을 언제 수행했는지 기록하고 조회하는 서비스다. 수집기 장애 시 기록을 재전송하고, 요청이 몰리면 두 수집기와 조회 캐시로 부하를 나눈다.

LMS 제출용 ZIP의 최상위 폴더는 학번 `32222197/`이며, 아래 실행 경로는 이 폴더를 기준으로 한다.

## 운영 콘솔 실행

ZIP을 모두 푼 다음 Windows에서는 [CONSOLE.cmd](CONSOLE.cmd)를 더블클릭한다. macOS에서는 압축을 푼 폴더의 터미널에서 `bash CONSOLE.command`를 실행한다. 기본 브라우저가 열리며 터미널에 표시된 로컬 주소로도 들어갈 수 있다. Python 3.10 이상과 OpenSSL이 필요하다. Windows에서는 PATH의 OpenSSL이나 Git for Windows에 포함된 실행 파일을 찾는다. 종료하려면 터미널에서 Ctrl+C를 누른다.

| 메뉴 | 화면에서 할 수 있는 일 |
|---|---|
| 이벤트 전송 | 시험 이벤트나 하트비트를 저장하고, 같은 ID를 재전송해 중복 응답과 현재 집계를 확인한다. |
| 장애 실험실 | 수집기 전환, 주 저장소 전환, 백업 복원, 보조 경로 자동 복귀, 10배 부하, 권한·정책 검사를 실행한다. 회차별 지표·타임라인·ID를 확인하고 결과 JSON을 저장한다. |
| 복구 추적 | 12월 12일에 실제로 보낸 5개 ID를 맥북 저장, 학교 반영, 재전송 후 단계로 따라간다. |
| 성능·비용 | 학교 부하 3회, 장애 중 승인, 복원 수치를 비교하고 개발자 수에 따른 월 비용을 계산한다. |

**첫 실험**은 ‘장애 실험실 → 수집기 전환 → 격리 환경에서 실행’이다. 현재 실행은 이 컴퓨터에 임시 TLS 수집기와 SQLite 저장소를 띄운다. 각 실험이 끝나면 해당 임시 프로세스와 DB를 정리한다. 일반 이벤트 전송에 쓴 콘솔 DB는 사용자 폴더에 유지한다. 학교·가정의 측정 기록에는 회차와 측정 시점이 별도로 표시된다.

12월 12일에 실습을 마치고 학교 VPC 자원 16개를 정리했다. 로컬 콘솔과 저장된 학교·가정 실측 결과는 ZIP에서 확인할 수 있다. [최종 자원 정리 기록](evidence/school/final-cleanup/cleanup-result.json)

학교 VPC를 다시 배포한 뒤, 학교 VPN에 연결되고 해당 VPC용 비공개 `client.json`이 있는 PC에서는 `python -I tools/console/run.py --school "client.json의 실제 경로"`로 학교 집계 조회와 합성 이벤트 전송을 선택할 수 있다. 이 모드에서도 장애·부하 시험은 PC의 격리 환경에서만 실행된다. 두 기기의 실제 VPN 전환 절차는 [기본 송신기 복귀 시험](tools/return-test/README.md)에 있다.

![로컬 콘솔에서 실행한 주 저장소 장애 전환](evidence/local/console/store-browser.png)

![구성도](docs/diagrams/architecture.png)

본문은 [최종 보고서](docs/REPORT.md), 종전 §1~16과 회차별 원자료 표는 [상세 실험 부록](docs/EXPERIMENT-DETAIL.md)에서 확인할 수 있다. 아래 및 이전 기록의 세부 절 번호는 이 부록을 가리킨다.

12월 12일 집에서 기본 송신기의 학교 VPN 연결을 끊자 새 로그 5건이 맥에 저장됐다. 재연결 후 학교 DB에 같은 ID가 각각 한 번씩 들어갔고, 기존 대시보드 집계는 297,278건에서 297,283건이 됐다. 같은 5건을 다시 보내도 집계는 그대로였다. 보고서 14장에 측정 방법과 시각을 정리했다. [실측 결과](evidence/home-return/RESULT.json) · [재현 방법](tools/return-test/README.md)

## 학교 실측 주요 수치 (DKU Cloud, 2026-11-22)

|쿼리 수정 뒤(저장소 1대 구성), 망 내부 실험 부하기 5회 중앙값|수집기 1대|수집기 2대|
|---|---:|---:|
|10배 부하 평균 RPS|396|499 (+26%)|
|오류|1.85%|0.35%|
|오류 1% 목표 미달|4/5회|0/5회|
|전체 p95|213 ms|361 ms|
|조회 p95|102 ms|35 ms|

- 수집기 장애(서비스 중단·네트워크 단절·VM 강제 정지): 재전송 뒤 모두 누락 0·중복 0. 2대면 다른 수집기로 넘긴 뒤에도 실패한 요청(재전송 전 실패) 0~0.42%, 첫 HTTP 시도 실패는 약 9~42%.
- 저장소 유실: 수정한 app과 30초 자동 백업으로 5회 모두 ACK 유실 0. 복구 11.7~22.5초(15초 목표 2회 미달).
- 조회 집계의 전체 스캔을 고쳐 1대 처리량이 121→396 RPS가 됐다. 고치기 전에는 수집기를 늘려도 빨라지지 않았다.
- 이전 3대 구성에 저장소 복제·증분 백업을 넣은 뒤(보고서 §8.7·§9.10):
  - 저장소 VM 강제 정지 5회: 재전송 전 실패 0%, 유실 0.
  - 저장소 자료 유실 4회(송신 보관): 재전송 뒤 유실 0. 보관 없이 잰 1회는 7건 유실.
  - 저장소 2곳 동시 유실 최종 3회: 유실 0, 복구 18.7~20.6초(미달)에서 절차 개선 뒤 11.0~12.0초(달성).
  - 3대 동시 강제 정지(호스트 장애 모의)와 PC 측 VPN 경로 차단(VPN 장애 모의) 각 3회: 복구 뒤 유실 0.
  - 100명 가정 240 RPS, 이전 구성(VM 3대)·5분·PC·VPN 경유: 239.9 RPS, p95 100.09 ms(예정 시각 기준), 재전송 전 실패 0%. 300~540 RPS 단계(480 통과, 540 미달)도 이 구성의 값.
- **최종 구성: VPC app·data tier와 VM 5대.** 기존 3대를 지우고 새로 만든 뒤 235,424행을 옮겨 누락 0·중복 0. 재구성 뒤 장애 실험 8회에서 최종 유실 0, 복원 RTO 10.6~13.1초. 240 RPS 1분 시험: 239.7 RPS, p95 682.63 ms(예정 시각 기준) / 437.09 ms(요청 시작 기준), 재전송 전 실패 0%(첫 시도에서 시간 초과된 쓰기 24건은 다른 수집기에서 성공), 재전송 뒤 누락·중복 0. 2026-12-01에 같은 코드로 16개 자원을 지우고 다시 만들어 243,031행 복원, ID 누락·중복 0, No changes까지 확인(상세 실험 기록 §5.7).
- 1차 교차 측정 30회는 부하기 분할 버그로 폐기했다(보고서 §9.7).
- 2026-12-09 로컬 모의(학교 값 아님, 보고서 §8.8): 두 수집기는 학교 VPN·가상 라우터·app 공인 IP를 함께 쓴다. 학교 실습망은 VPN 안에서만 닿아 학교에서는 독립된 두 번째 진입로를 만들 수 없다. 서로 따로 끊을 수 있는 두 경로를 PC에 만들어 같은 송신기·수집기 코드로 시험했다. 본인 PC(Windows)에서 경로 A를 끊은 3회 모두 차단 중 새 이벤트 200건이 A 복구 전에 B로 저장됐고, 스풀에만 남은 것은 0건, 첫 성공은 2초 안이었다(evidence/local/39-two-path.txt). 같은 PC의 1차 실행은 시험 중계기 문제로 FAIL이었고 그 기록도 남겼다(39-two-path-run1-relayreset.txt). 공유용 출력에서 실제 값을 걸러 내는 관문은 보고서 §6.4, tools/share_safe.py다.
- 삭제 후 재생성: 서비스까지 163초, 34,623건 복원까지 193초.
- [수집기 장애 전환 시연 (MP4, 61초)](evidence/school/27_demo_failover.mp4)

학생이 직접 확인한 명령·결과는 [검증 기록](docs/VERIFY-CHECKLIST.md), AI에 맡긴 작업과 검산 과정은 [AI 활용 기록](ai-log.md)에 있다.

## 폴더

|경로|내용|
|---|---|
|app/|수집기·저장소, 송신기, 자동 백업, readiness 검사, 운영 콘솔 화면|
|tests/|내구성, 복제, 접근 권한, 장애 전환, 정책 검사 회귀 테스트. 실행 명령은 `python -m unittest discover -s tests -v`|
|terraform/loadgen/|망 내부 임시 부하기(별도 state, 측정 후 삭제)|
|tools/systemd/|복제본 서비스, 백업·알림 timer|
|tools/school-failover.py, school-resilience.py, school-capacity.py|복제 구성의 장애·복원·수용량 실험|
|terraform/vpc/|최종 구성: VPC, tier, ACL, 포트 포워딩, VM 5대|
|terraform/school/|이전 구성(Shared Network, VM 3대). 지금은 state가 비어 있음|
|tools/school-experiment.py|학교 S1·S2·비교·백업 실험|
|tools/school/|학교 배포, plan 검사, 캡처와 제출 파일 검증|
|tools/experiment.py|Windows 로컬 실험|
|tools/two-path-test.py|독립된 두 진입 경로 모델에서 한 경로 차단(로컬, 2026-12-09)|
|tools/share_safe.py|공유용 출력 관문: 실제 값·키 모양 가림, 자격증명 화면 거부(2026-12-09)|
|scenarios/|시나리오별 기록(보고서 §8~10과 동일)|
|evidence/school/|학교 장애·부하 시험 원자료, 타임라인, 실행 로그, 배포 및 서비스 상태 캡처|
|evidence/local/, evidence/cmd/|Windows 로컬 원본과 화면|
|docs/|보고서, SLO, 구성도와 흐름도(SVG·PNG)|

## 학교 재현 (최종 VPC 구성)

필요: Windows, 학교 VPN, Python 3.10(psutil, Pillow), Terraform 1.9.8, TFLint 0.55.1, OpenSSH, Git for Windows(OpenSSL). terraform과 tflint는 PATH에서 실행되어야 한다(스크립트도 PATH에서 찾는다).

저장소 위치는 고정하지 않는다. 아래 명령은 **저장소 폴더에서** 실행하고, 공백·한글이 든 경로는 따옴표로 감싼다. 키·토큰·인증서는 저장소 밖 작업 폴더에만 생긴다. evidence 안의 옛 로그에는 당시 위치(Downloads)가 남아 있으며 증거라서 고치지 않았다.

### 1. 작업 폴더 준비 (공통)

```powershell
$work = "$env:LOCALAPPDATA\DKU-InfraAudit\work"
New-Item -ItemType Directory -Force $work | Out-Null
Copy-Item tools\school\* $work -Recurse -Force
Set-Content -LiteralPath "$work\repo-root.txt" -Value (Get-Location).Path -Encoding UTF8
Copy-Item terraform\vpc\terraform.tfvars.example "$work\vpc.tfvars"
ssh-keygen -t ed25519 -C auditlab -f "$HOME\.ssh\auditlab_ed25519"
```

- `$work\..\secret.tfvars`에 `api_key`, `secret_key` 두 줄을 직접 넣는다. 저장소에는 넣지 않는다.
- `$work\vpc.tfvars`의 `admin_cidr`에는 VM이 보게 될 VPN 출구 주소(/32), `ssh_public_key`에는 위에서 만든 `.pub` 한 줄을 넣는다.
- 빠진 값이 있으면 각 스크립트가 무엇을 어디에 만들지 알려 주고 멈춘다(`python -I "$work\settings.py"`로 미리 확인).

### 2. 코드 검사와 plan

```powershell
terraform -chdir=terraform/vpc init
terraform -chdir=terraform/vpc fmt -check
terraform -chdir=terraform/vpc validate
tflint --chdir=terraform/vpc
python -I "$work\tf_vpc.py" plan          # 16개 자원 plan, 정책 4종, 가린 상세는 evidence에
```

plan의 이름·건수를 사람이 읽은 뒤, ACL·포트 포워딩이 들어 있으므로 운영자가 직접 적용한다. 정책 검사기는 규칙 위반이면 1, 자기 fixture를 잘못 판정하면 2로 끝나므로 0이 아니면 적용하지 않는다. 적용은 반드시 검토한 저장 plan 파일로 한다(`terraform apply`만 치면 아무도 읽지 않은 새 plan이 만들어진다).

```powershell
python -I "$work\tf_vpc.py" saved         # 정책과 해시 재검사
if ($LASTEXITCODE -ne 0) { throw "Reviewed plan check failed" }
terraform -chdir=terraform/vpc apply "$work\vpc.tfplan"
python -I "$work\tf_vpc.py" verify
python -I "$work\wait_vpc_ready.py"       # 새 VM: SSH 열림 + cloud-init 끝(아래 판정)
python -I "$work\firewall_vpc.py"         # 운영자가 직접: 표시된 VM 방화벽 규칙을 보고 yes
```

**cloud-init 준비 판정.** 이 VPC에서는 VM이 학교 패키지 미러에 닿지 않아 cloud-init의 패키지 갱신이 멈추고, 끝나도 상태가 `error`다. 그래서 `done`만 기다리지 않는다. `wait_vpc_ready.py`는 5대의 SSH가 열린 뒤 90초 넘게 도는 패키지 갱신만 멈추고, 상태가 `done` 또는 `error`가 되면 각 VM의 ufw 상태를 보여 준다. 준비 완료의 기준은 cloud-init 상태가 아니라 **SSH 접속, `ufw status: active`**, 그리고 방화벽 적용 뒤 `vpc_checks.py`의 서비스·접근 경로 결과다(deploy_vpc.py도 ufw가 active가 아니면 멈춘다).

- `wait_vpc_ready.py`를 쓸 때: VM을 새로 만든 직후(최초 apply, 삭제 후 재생성). 
- `nodes.py`로 충분할 때: VM이 이미 있고 cloud-init이 끝난 상태에서 SSH 연결만 확인할 때.

### 3-A. 새로 구축 (빈 저널)

```powershell
python -I "$work\deploy_vpc.py" --prepare-only   # 이 작업 폴더 전용 CA·역할별 토큰 6개 생성(이전 tokens.json에는 없는 2개만 추가)
python -I "$work\deploy_vpc.py" --rehearsal      # VM 없이 같은 설정으로 로컬 쓰기·조회 확인
python -I "$work\deploy_vpc.py"                  # MTU, 앱, 복제본, 백업, 포워딩 경유 쓰기·조회 확인
```

빈 작업 폴더에서 1·2단계 준비와 3-A의 앞 두 줄은 `tools\fresh-folder-check.py`로 검증했다(evidence/local/21-fresh-work-folder.txt, 시험용 값, 클라우드 접근 없음).

### 3-B. 백업에서 이전

```powershell
python -I "$work\deploy_vpc.py" --restore final-events-YYYYMMDDhhmmss.db   # 작업 폴더에 둔 DB 사본
python -I "$work\vpc_checks.py" final-events-YYYYMMDDhhmmss.db            # 서비스·ID·접근 경로
```

이전 작업 폴더의 CA·토큰을 그대로 쓰려면 `--reuse-old-pki`를 붙인다.

2026-12-06 코드 변경:
- 저장소 내부 토큰을 역할별로 나눴다. 수집기는 기록·집계만, 복제는 증분 읽기만, 백업은 증분 읽기와 백업 완료만 할 수 있다(보고서 §6.5). 2026-12-07에 학교 store·replica·backup에 적용했다(아래 3-C).
- 송신기 설정에 `"mirror": "<다른 장치의 경로>\\spool.db"`를 넣으면 두 스풀에 모두 쓴 뒤에만 `kept: true`를 알린다. 한쪽 실패는 종료 코드 3(보고서 §6.6). 같은 디스크의 다른 폴더는 그 디스크 고장을 막지 못한다.

2026-12-07 코드 변경(로컬에서만 검증):
- 송신기 종료 코드: 0 전송 완료, 1 일부 미전송(스풀에 보관), 3 모든 사본에 보관 못 함(같은 파일을 두 경로로 준 경우 포함), 4 같은 ID·다른 본문(거부, 기존 기록 보존), 5 스풀을 읽을 수 없음(‘대기 0건’과 다름).
- plan 정책은 마지막 줄 `EVIDENCE verdict=pass|violation|checker_error`로 판정한다(종료 코드 0·1·2). 새 폴더 검증기는 `python -I -X utf8 tools\fresh-folder-check.py <out.txt> --offline-policy`로 terraform 없이 합성 plan 판정만 확인할 수 있다.
- 비밀값 대조(`package.py ... --verify`)는 있는 자료만 읽고 `exact values: full / partial (...; missing: ...) / none`과 자료별 상태를 출력한다. 값은 출력하지 않는다.

### 3-C. 기존 VPC에 역할 토큰 적용 (2026-12-07 추가)

VM을 다시 만들지 않고 store·replica·backup의 앱과 설정만 바꾼다. 토큰 값은 출력하지 않는다.

```powershell
python -I tools\school\roles_vpc.py plan       # 읽기만: VM 설정이 PC 사본과 같은지, 바뀔 키 이름
python -I tools\school\roles_vpc.py apply      # yes 입력, 각 VM에 /etc/infra-audit/rollback-<시각> 보관
python -I tools\school\roles_vpc.py check      # collector-1에서 토큰 6개 x 경로 4개, 정상 백업 1회
python -I tools\school\roles_vpc.py rollback --stamp <시각>   # 문제 시 되돌리기
```

2026-12-07 학교 실측: 48개 조합 모두 기대한 응답 코드(201·200·403·409) 그대로, 수집기 토큰의 /backup-ack 403(두 저장소), 백업 표시 243,273→243,275(evidence/school/vpc-roles/).

보조 스풀을 실제 USB에 두고 복구를 시험하려면 `python tools\usb-spool-test.py --usb D:\`를 쓴다(D:는 USB 드라이브 문자). 2026-12-07 본인 PC 실측: 200건, 누락 0, 중복 0(evidence/local/34-usb-spool-recovery.json).

### 4. 실험

```powershell
$c = "$work\pki-vpc\client.json"
python tools\school-experiment.py s1 --config $c --out evidence\school\vpc
python tools\school-failover.py check --config $c
python tools\school-failover.py store-off --config $c        # store-loss, all-off, both-loss
python tools\school-capacity.py --step 240x60 --label vpc --out evidence\school\vpc-new --config $c
python tools\sender-spread.py school --config $c --out evidence\school\vpc-sender-spread.json
```

삭제·재생성 절차는 docs/RECREATE-RUNBOOK.md에 있다. 이전 Shared Network 구성(terraform/school, `pki\client.json`)의 명령과 실험기(school-durability, school-faults, school-internal-load)는 기록용으로 남겼다.

### 5. 두 진입 경로와 공유용 출력 (2026-12-09 추가, 로컬)

```powershell
python -I tools\two-path-test.py                  # A 차단 3회, B 차단 1회, 둘 다 차단 1회 (약 5분)
python -I tools\share_safe.py --root <작업 폴더> run --out "$work\share\plan.txt" -- python -I "$work\tf_vpc.py" plan   # 걸러낸 출력만 보이고 저장
python -I tools\share_safe.py check "$work\share\plan.txt"                                        # 남은 값이 있으면 1
```

송신기 설정의 `cooldown`(초, 기본 5)은 실패한 경로를 그 시간 동안 맨 뒤로 보낸다. 0이면 예전 동작이다.

## Windows 로컬 재현

```powershell
python -m pip install -r requirements-lab.txt
python tools/experiment.py s1 evidence/local/repeat-s1
python tools/experiment.py s2 evidence/local/repeat-s2
python tools/experiment.py backup evidence/local/repeat-backup
python tools/check-plan-policy.py
```

## 최종 VPC 5분 시험과 로컬 재검산

12월 11일 240 RPS를 5분씩 3회 송출했다. 예정 시각 기준 p95는 265.47 / 764.48 / 897.73ms였다. 각 회차에 보낸 쓰기 ID 18,000개는 재전송 뒤 모두 저장됐고 중복 저장 행은 0개였다. [회차별 측정표](evidence/school/vpc-final-5min/SUMMARY.csv)와 [학교 진입 경로 확인 결과](evidence/school/vpc-final-5min/PATHS.md)를 함께 제공한다.

PowerShell에서 저장소 루트를 기준으로 기존 최종 학교 자료를 다시 계산한다. 학교에 접속하거나 실험 데이터를 변경하지 않는다.

~~~powershell
$run = (Get-ChildItem -Directory evidence/school/vpc | Where-Object Name -like '*capacity-vpc-240rps-60s').FullName
python tools/check-capacity-csv.py "$run"
Get-ChildItem -Directory evidence/school/vpc-final-5min/runs | ForEach-Object { python tools/check-capacity-csv.py $_.FullName }
python -m unittest discover -s tests -v
~~~

학교에서 별도 측정할 때는 tools/school-capacity.py의 --out으로 새로운 폴더를 지정할 수 있다. 장시간 결과는 기존 60초 회차와 구분한다. 제출 전 개인 PC에서 현재 ZIP을 검증할 때는 tools/school/package.py의 --verify에 현재 ZIP 경로를 넣고 결과의 해시와 exact values 범위를 확인한다.

## 장애 범위와 제출본 검사

학교 장애 구간의 쓰기 성공 ID는 `python tools/check-failover-window.py`로 재집계한다. 두 수집기·저장소 쌍을 번갈아 정지한 로컬 시험 원자료는 [회차별 ID와 복구 전후 결과](evidence/local/45-site-failover.json)에 있다. 12월 12일에는 집의 별도 맥북을 보조 저장소로 사용했다.

학생 PC에서 최종 ZIP의 실제 자격증명을 대조하는 명령과 결과표 위치는 [공개 전 확인](docs/PUBLISH-CHECK.md) 마지막 절에 있다.

12월 12일 집 Wi-Fi에서 Windows 송신기의 학교 VPN을 끊은 뒤 생성한 5건이 맥북에서 모두 승인됐다. 재연결 전에 맥 SQLite의 고유 ID 5개와 송신 ID가 일치했고, 확인 직후에도 학교 두 포트 모두 연결되지 않았다. 첫 로그는 세 번째 시도에 승인됐고 생성부터 승인까지 2.170초가 걸렸다. 재연결 후 학교에서 새 쓰기 1건을 승인했다. 이 시험의 보조 저장소는 집의 맥북이다. 02:33 회차에서는 맥 저장까지 확인했다. 03:48에 시작한 별도 회차에서 신규 5건의 학교 자동 반영을 확인했다. 학교 VPN 장비 자체는 두 시험에서 계속 운영됐다. [결과 JSON](evidence/home-failover/RESULT.json) · [실행 메모](evidence/home-failover/RUN-NOTE.md) · [시험 코드](tools/home-failover/README.md)
