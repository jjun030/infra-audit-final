# 최종 구성 삭제·재생성 절차

## A. 최종 VPC 재생성 (2026-12-01 실행, 보고서 §5.7)

대상은 terraform/vpc state의 **16개 자원**이다: VPC 1, tier 네트워크 2, ACL 목록 2, ACL 규칙 2, 공인 IP 2, 포트 포워딩 2, VM 5(`auditlab-vpc-store`, `-replica`, `-backup`, `-collector-1`, `-collector-2`). 다른 VM 6대는 대상이 아니다. 삭제는 expunge라 되돌릴 수 없다.

|순서|실행|주체|통과 조건|
|---:|---|---|---|
|1-2|`vpc_recreate_precheck.py`: 대상 전 목록, 주 저장소 DB를 PC로 백업, 기록 ID 대조, 로컬 복원, 삭제 plan(110)|AI|ID 누락 0, 복원 누락 0, 16 destroy, 대상 밖 VM 0|
|3|`terraform -chdir=terraform/vpc apply -destroy`|**본인**|16 destroyed|
|4|`tf_vpc.py plan` → `tf_vpc.py saved` → `terraform -chdir=terraform/vpc apply "<work>\vpc.tfplan"`|plan은 AI, apply는 **본인**|16 add, 정책 통과(종료 코드 0), 저장 plan 해시 = 검토한 plan 해시|
|5|`wait_vpc_ready.py`(114), `firewall_vpc.py`|방화벽은 **본인**|5대 SSH 접속, ufw active, 방화벽 차이 0. cloud-init은 VPC 밖 패키지 갱신이 멈춰 `error`로 끝나며, 그 갱신만 중단하고 나머지(사용자·키·ufw)가 적용됐는지로 판정|
|6|`deploy_vpc.py --restore <1단계 사본>`(115), `vpc_checks.py`(116)|AI|4대 서비스·health timer active, 백업 timer active, 포워딩 경유 쓰기·중복·권한 확인, PC 백업 ID 누락·중복 0, 경로 15개 일치|
|7|`code_checks.py`(118), `cloud_vms.py`(119)|AI|No changes, VM 11대 중 auditlab-vpc 5대|

### 검토한 대상과 적용할 plan을 맞추는 법 (2026-12-06 보강)

2026-12-01 실행에서 4단계는 저장된 plan 파일을 적용했고(112의 plan 해시), 3단계 삭제는 `apply -destroy`의 확인 화면에서 16개 대상을 읽고 yes를 입력했다. 다음 실행부터는 아래 순서를 지킨다. 이 보강은 로컬 합성 plan으로만 시험했고 학교에서 다시 실행하지 않았다.

1. `tf_vpc.py plan`이 plan을 `<work>\vpc.tfplan`에 저장하고 그 SHA-256과 정책 통과 판정을 `vpc.review.json`에 함께 기록한다. 새 검토를 시작하면 이전 기록을 무효화한다. 사람이 읽는 대상 목록·건수·정책 결과는 이 파일에서 나온 것이다.
2. 정책 검사기 종료 코드가 0인지 본다. 1은 규칙 위반, 2는 검사기 자신의 fixture 판정 오류다(어느 쪽이든 적용하지 않는다).
3. 적용 직전 `tf_vpc.py saved`로 저장 plan의 해시가 1의 값과 같은지와 대상 목록을 다시 본다. 동일한 파일에 정책을 다시 검사한다. 명령이 0으로 끝날 때만 다음 단계로 간다.
4. `terraform apply "<work>\vpc.tfplan"`처럼 **그 파일을** 적용한다. 그 사이 state가 바뀌었으면 Terraform이 오래된 plan이라며 거부한다.
5. 삭제도 같은 방식이 안전하다: `terraform plan -destroy -out <work>\vpc-destroy.tfplan`으로 저장해 대상을 읽은 뒤 그 파일을 적용한다.

## B. 이전 Shared Network 구성 (기록)

2026-11-23에 이 절의 1~3단계(백업, 삭제 plan, 삭제)만 실행해 기존 3대를 지웠다. 4단계 이후는 실행하지 않았고 VPC 절차(README 2·3-B)로 대체했다.

삭제는 expunge라 복구되지 않는다. 소유자가 대상 3대(`auditlab-store`, `auditlab-collector-1`, `auditlab-collector-2`)를 확인하고 승인한 뒤에만 실행한다.

사전 점검은 [evidence/school/72_recreate_precheck.txt](../evidence/school/72_recreate_precheck.txt)에 있다. 백업 무결성, 기록된 ID 대조, 로컬 복원, 3 destroy·3 add plan까지 확인했고 apply는 하지 않았다.

|순서|실행|주체|통과 조건|
|---:|---|---|---|
|1|`recreate_precheck.py`|AI|최신 DB 사본, 누락 0|
|2|`tf_stage.py plan final-destroy`|AI|대상 3대, 3 destroy|
|3|`tf_stage.py apply final-destroy`|승인 뒤 AI|다른 6대 변동 없음|
|4|작업 폴더의 `known_hosts`를 다른 이름으로 보관|AI|새 VM 키만 새로 고정|
|5|`tf_stage.py plan final-recreate`, `apply final-recreate`|AI|3 add, 정책 통과|
|6|`nodes.py`|AI|SSH, cloud-init 완료|
|7|`firewall_rules.py`|**소유자**|표시된 규칙 확인 후 yes|
|8|`deploy.py`, `install_ops.py`, `deploy_resilience.py`|AI|health·쓰기·조회 정상|
|9|`restore_journal.py <1단계의 사본>`|AI|누락 0·중복 0, 복제본·백업 수렴|
|10|`access_matrix.py --narrow`, S1, `code_checks.py`|AI|불일치 0, SLO 달성, No changes|

3단계부터는 시험하지 않았다. 3단계와 8단계 사이에는 서비스가 중단되며, 그동안의 이벤트는 송신기 스풀에 남는다.
