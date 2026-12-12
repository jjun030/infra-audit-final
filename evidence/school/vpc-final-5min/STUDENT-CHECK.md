# 학생 확인 항목 — 모두 미확인

아래는 본인이 직접 실행해 확인할 항목이다. 결과를 주기 전까지 모두 **미확인**이다.

|번호|확인|명령|볼 줄·열|기대|상태|
|---|---|---|---|---|---|
|1|Terraform drift(학교 VPN 필요, 변경 없음)|`terraform -chdir=terraform/vpc plan -detailed-exitcode` (작업 위치의 state·tfvars 사용) 뒤 `"exit $LASTEXITCODE"`|마지막 메시지와 종료 코드|`No changes.`, exit 0 (2 = 차이 있음, apply 금지 / 1 = 오류)|미확인|
|2|한 회차 송신 ID와 저장 ID 차이|`$d='runs\<r1 폴더>'; $s=(Import-Csv "$d\requests.csv" \| ? mode -eq 'write').id; $t=(Get-Content "$d\ids.json" -Raw \| ConvertFrom-Json).stored; "sent=$($s.Count) stored=$($t.Count) missing=$(@(Compare-Object $s $t \| ? SideIndicator -eq '<=').Count)"`|mode·id, stored|sent=18000 stored=18000 missing=0|미확인|
|3|p95와 오류율 재계산|`$r=Import-Csv "$d\requests.csv"; $k=[math]::Ceiling(0.95*$r.Count)-1; ($r \| % {[double]$_.from_schedule_ms} \| sort)[$k]; @($r \| ? success -eq '0').Count`|from_schedule_ms, success|SUMMARY.csv의 p95_from_schedule_ms, failed_after_other_collector와 같음|미확인|

- terraform은 이 PC의 PATH에 없어 AI가 실행하지 않았다.
- `tf_vpc.py plan`은 **새로 만들 자원이 정책을 지키는지** 보는 검사(정책 판정·해시 기록)이고, 위 1번 drift 확인(실제 자원과 코드가 같은지)과 목적이 다르다.
