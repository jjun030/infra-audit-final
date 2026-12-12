# 평가 항목별 증빙 위치

PDF 열은 표지를 1쪽으로 센 최종보고서 쪽수이고 상세 부록의 절 번호는 docs/EXPERIMENT-DETAIL.md를 가리킨다. 최종 배포는 VPC의 VM 5대, 이전 배포는 Shared Network의 VM 3대다.

|영역|세부 기준|배점|PDF|상세 부록|ZIP 안의 증빙|구성|
|---|---|---:|---|---|---|---|
|기획·요구사항|문제와 사용자|2|2|§2.1|`app/service.py`|-|
|기획·요구사항|우선순위와 수치 목표|3|2|§2.2~2.3|`docs/SLO.md`|-|
|기획·요구사항|규모 가정과 산정 근거|3|2|§2.4, §9.10, §5.6|`evidence/school/resilience/*capacity-two-way-240rps-300s`, `evidence/school/vpc/*capacity-vpc-240rps-60s` 및 `evidence/school/vpc-final-5min/SUMMARY.csv`|이전 5분·최종 1분과 5분|
|인프라 설계|아키텍처·워크플로우 도식과 구현의 일치|4|3~4|§3, §4|`docs/diagrams/architecture.svg`, `docs/diagrams/flow-deploy.svg`, `docs/diagrams/flow-deploy-shared.svg`, `terraform/vpc/main.tf`|최종·이전 그림 분리|
|인프라 설계|이중화와 SPOF 제거|5|3·6·9·13~15|§3.3, §5.6, §6.6, §8.7, §8.8|`evidence/school/93_vpc_checks.txt`, `evidence/school/vpc/*failover-store-off-retain-r1`, `evidence/local/34-usb-spool-recovery.json`(PC NVMe + 실제 USB, 2026-12-07 본인 PC), `evidence/local/39-two-path*.json`(독립 두 경로 모델, 2026-12-09 로컬), `app/sender.py`(경로 선택), `evidence/local/46-school-failover-windows.json`(학교 정지 구간 대조), `evidence/home-return/RESULT.json`(맥·학교 DB ID 및 자동 복귀)|최종·이전, PC 스풀·두 경로 모델은 로컬, 맥·학교 복귀는 가정 실측|
|인프라 설계|부하 분산·확장·캐시|5|3·7|§9.2~9.8, §9.12|`app/sender.py`, `tests/test_sender_spread.py`, `evidence/local/20-sender-spread`, `evidence/school/vpc-sender-spread.json`|§9.2는 이전, 분산 확인은 최종|
|인프라 설계|네트워크와 접근 경로 분리|3|3·10|§6.1|`terraform/vpc/main.tf`, `evidence/school/116_vpc_recreate_checks.txt`|최종|
|인프라 설계|대안 비교와 트레이드오프|3|4|§3.4|`terraform/vpc/main.tf`, `evidence/school/116_vpc_recreate_checks.txt`|-|
|구축·재현성|서비스 동작|4|5·8|§5.6, §5.7|`evidence/school/91_deploy_vpc.txt`, `evidence/school/115_vpc_recreate_deploy.txt`, `tests/`|최종|
|구축·재현성|Terraform 배포와 destroy 후 재생성|5|5|§5.6-1, §5.7, §11|`evidence/school/110_vpc_recreate_precheck.txt`, `evidence/school/118_vpc_recreate_no_changes.txt`, `evidence/school/vpc-recreate`, `evidence/local/23-readme-walkthrough.txt`, `evidence/school/12_apply_recreate.txt`|최종 16개 재생성, 이전 3대 재생성|
|구축·재현성|fmt·validate 통과와 변수 분리|3|5·10|§5.6-1|`evidence/school/104_checks_new_location.txt`, `terraform/vpc/variables.tf`, `terraform/vpc/terraform.tfvars.example`|최종|
|검증·수치|부하 테스트와 병목 분석|5|7~8|§9.2~9.10|`evidence/school/raw`, `evidence/school/resilience/*capacity-two-way-540rps-60s`|이전(병목 분석·300~540 단계 모두)|
|검증·수치|장애 주입과 페일오버 측정|4|6|§8, §5.6|`evidence/school/followup`, `evidence/school/vpc/*s1-c2`, `evidence/hands-on`|이전·최종|
|검증·수치|SLI·SLO 정의와 달성 여부|3|2·6~9|§2.3, §5.6, §8~10|`docs/SLO.md`|-|
|검증·수치|백업·복구와 RPO·RTO 측정|3|9|§10, §5.6|`evidence/school/vpc/*both-loss-runbook-r1`, `evidence/school/resilience/*failover-both-loss-runbook-r9`|최종 3회 RTO 10.6~13.1초, 이전 개선 전후|
|보안·DevSecOps|접근 제어·최소 권한·네트워크 분리|3|10|§6.1|`evidence/school/116_vpc_recreate_checks.txt`, `evidence/school/93_vpc_checks.txt`, `evidence/school/76_access_after_narrowing.txt`, `evidence/local/24-role-matrix.json`(§6.5, 로컬), `evidence/school/vpc-roles/20261207T085104Z-check.json`(학교, 2026-12-07)|최종 15개 경로(학교), 내부 토큰 역할 분리(학교 store·replica·backup 적용)|
|보안·DevSecOps|Terraform 정적 분석과 조치|3|10|§6.2|`evidence/school/14a_tflint_all_before.txt`, `evidence/school/14b_tflint_all_after.txt`, `evidence/school/101_code_checks_vpc.txt`|이전·최종|
|보안·DevSecOps|Policy as Code 또는 파이프라인|2|10|§6.3|`tools/plan-policy-vpc.py`, `evidence/school/83_plan_vpc.txt`, `evidence/school/112_plan_vpc_recreate.txt`, `evidence/local/27-plan-policy-selftest.txt`|최종(학교), 자체 fixture 판정(로컬)|
|보안·DevSecOps|시크릿 관리와 라이선스 정리|2|10~11|§6.4|`docs/PUBLISH-CHECK.md`, `tools/share_safe.py`·`evidence/local/40-share-safe-fake.json`(공유 전 관문, 2026-12-09), `THIRD_PARTY.md`|-|
|AI 활용|활용 범위와 방법, 사전 설계·지침|2|11|§14|`ai-log.md`, `docs/SLO.md`|-|
|AI 활용|AI 결과를 확인한 방법|3|11|§14|`docs/VERIFY-CHECKLIST.md`, `evidence/hands-on`, `evidence/school/vpc-recreate`|-|
|AI 활용|AI가 틀린 사례 2건 이상 분석|3|11|§9.7, §14|`ai-log.md`|-|
|창의·상용화|문제 선택과 차별점|2|2·12|§13.1|`app/service.py`|-|
|창의·상용화|월 비용과 사용자당 비용|3|12|§13, §9.11|보고서 §13 표(최종 5대, $60.07·$60.65), §9.11 표(이전 3대, $24·$36)|기준 구성을 표마다 적음|
|창의·상용화|규모 변화와 위험 요소|2|12|§2.4, §13.2|보고서 §2.4(백업 디스크 교체 피크 기준 약 129일, 정상 3부 기준 약 172일)|-|
|시나리오 대응|상황 설정과 대응 목표|4|6~7|§8.1, §9.1|`scenarios/S1-collector-failure.md`, `scenarios/S2-tenfold-load.md`|-|
|시나리오 대응|재현·대응 증거, 타임라인·로그·캡처|6|6~7|§8~10, 부록 A~B|`evidence/school`, `evidence/hands-on`|이전·최종|
|시나리오 대응|개선 설계와 대응 전후 비교|6|6~7|§8.4, §9.8, §9.12, §10.6|`evidence/school/resilience/*failover-both-loss-rto-fixed-r5`, `evidence/local/20-sender-spread`|이전 중심, 최종 회귀는 §5.6|
|시나리오 대응|포스트모템|4|6~7|§8.6, §9.9, §10.5|`scenarios/backup-restore.md`|-|

학교 장애 중 쓰기 검산은 최종보고서 13쪽과 evidence/hands-on/student-review.json, 최종 제출 ZIP을 개인 PC에서 점검하는 방법은 docs/PUBLISH-CHECK.md에 있다.

송신 PC의 VPN 단절 중 맥으로 쓰기 전환은 보고서 14쪽에, 기본 송신기의 학교 자동 복귀와 재전송 후 중복 검증은 15쪽에 있다. [장치 간 전환](../evidence/home-failover/RESULT.json) · [자동 복귀 및 중복 검증](../evidence/home-return/RESULT.json)

안내서 3쪽의 사용 후 자원 정리는 보고서 5쪽에 기록했다. 12월 12일 16개 자원을 삭제한 뒤 학교 과제 VM 0대, 대상 밖 VM 6대 보존을 확인했다. [학교 자원 최종 정리 결과](../evidence/school/final-cleanup/cleanup-result.json)
