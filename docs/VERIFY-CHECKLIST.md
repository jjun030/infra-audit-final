# 본인 확인 체크리스트 (VPC 최종 구성)

**2026-12-01 10:55~11:00 KST에 서준영 본인이 수행했다.** 아래에 당시 기록과 직접 촬영한 화면을 첨부했다. 화면을 남길 때는 IP, 계정, 키를 가린다.

## 준비

PowerShell을 열고 저장소 폴더(ZIP을 푼 폴더)로 이동한다. 출력은 없다. 공백·한글이 든 경로는 따옴표로 감싼다.

```powershell
Set-Location "<저장소 폴더>"
```

2026-12-01 수행 때는 당시 위치인 `$HOME\Downloads\infra-audit`에서 실행했다(아래 본인 화면 1).

## 1. plan 직접 읽기 (클라우드 변경 없음, 약 10초)

```powershell
terraform -chdir=terraform/vpc plan -input=false "-var-file=$env:LOCALAPPDATA\DKU-InfraAudit\secret.tfvars" "-var-file=$env:LOCALAPPDATA\DKU-InfraAudit\work\vpc.tfvars"
```

- 기대: 마지막에 `No changes. Your infrastructure matches the configuration.`
- 표의 1행: 실행 시각, 마지막 줄 문구. 다른 문구(`Plan: ...`)가 나오면 **apply하지 말고** 그 줄을 적는다.

terraform은 README처럼 PATH에서 실행한다. 2026-12-01 본인 수행 때는 당시 작업자 PC의 `.work\terraform\terraform.exe`로 실행했다(아래 화면 1).

## 2. 보낸 ID와 저장 ID 직접 빼 보기 (변경 없음)

```powershell
$run = (Get-ChildItem "evidence\school\vpc\*runbook-r3").FullName
```

```powershell
$sent = @(Import-Csv "$run\requests.csv" | ForEach-Object id); $stored = @((Get-Content "$run\ids.json" -Raw | ConvertFrom-Json).stored)
```

```powershell
"sent=$($sent.Count) stored=$($stored.Count) diff=$(@(Compare-Object $sent $stored).Count)"
```

- 기대: `sent=155 stored=155 diff=0`
- 표의 2행: 세 숫자를 그대로 적는다.

## 3. 장애 전환 1회 (auditlab-vpc-collector-1의 서비스만 약 10초 멈춤, 약 40초)

```powershell
C:\Python310\python.exe tools\school-experiment.py s1 --config "$env:LOCALAPPDATA\DKU-InfraAudit\work\pki-vpc\client.json" --out evidence\hands-on
```

- 실행 중 콘솔에 아무것도 입력하지 않는다.
- 기대: 마지막 줄에 `'error_percent': 1 이하`, `'missing_after_replay': 0`, `'duplicate_rows': 0`, `SLO misses: none`
- 표의 3행: 네 값을 적는다.

## 12월 1일 학생의 실행 기록

```text
## 1. plan 직접 읽기 (클라우드 변경 없음, 약 10초) 실행시각: 10:55/ 마지막 줄 문구: No changes. Your infrastructure matches the configuration.

## 2. 보낸 ID와 저장 ID 직접 빼 보기 (변경 없음)
sent=155 stored=155 diff=0
실행시각: 10:57


## 3. 장애 전환 1회 (auditlab-vpc-collector-1의 서비스만 약 10초 멈춤, 약 40초)

실행시각: 11:00

내가본 값: 20261201T015838613435Z-s1-c2 {'peak_rps': 14, 'avg_rps': 10.0, 'p95_ms': 1098.44, 'error_percent': 0.0, 'missing_before_replay': 0, 'missing_after_replay': 0, 'duplicate_rows': 0, 'spool_pending': 0, 'client_cpu_percent': 30.3, 'first_success_after_stop_s': 0.11, 'outage_to_replay_complete_s': 21.85} SLO misses: none
```

본인이 찍은 화면: [1 plan](../evidence/hands-on/01_plan_no_changes.png), [2 ID 차집합](../evidence/hands-on/02_id_diff.png), [3 장애 전환](../evidence/hands-on/03_failover_s1.png)

원자료: [3번 실행의 CSV](../evidence/hands-on/20261201T015838613435Z-s1-c2/requests.csv), [IDs](../evidence/hands-on/20261201T015838613435Z-s1-c2/ids.json), [metrics](../evidence/hands-on/20261201T015838613435Z-s1-c2/metrics.json). 2번이 읽은 파일은 evidence/school/vpc/*runbook-r3.

## 2026-12-11 학생이 검토한 학교 5분 시험 결과

학생은 예정 시각 기준 최악 회차 p95 897.73ms로 세 회차의 2초 목표 충족을 판정했다. 1회차의 전환 후 요청 실패 17건과 재전송 뒤의 최종 쓰기 유실 0건을 구분했다. 시험은 Claude가 실행했고 Codex가 CSV와 ID를 재집계했다. 학생의 답변은 결과 해석에 해당한다. [실행 당시의 학생 직접 검산 항목](../evidence/school/vpc-final-5min/STUDENT-CHECK.md)은 원본대로 보존했다.
