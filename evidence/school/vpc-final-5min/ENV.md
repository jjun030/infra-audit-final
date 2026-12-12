# 측정 환경 (2026-12-11, 읽기 전용 확인)

실행자: Claude (Remote Control, 본인 PC에서 실행). 클라우드 변경 없음(terraform apply/destroy, 방화벽·ACL, VM 생성·삭제·재시작 모두 하지 않음).

|항목|확인 결과 (2026-12-11 04:44~04:46 UTC)|
|---|---|
|학교 VPN|TAP 어댑터 연결됨. 수집기 2개 포트와 SSH 포워딩 포트 열림(주소는 적지 않음)|
|client.json|키 이름만 확인: ca, collectors, layout, read_token, ssh, write_token. layout.stack = vpc, 역할 backup·collector-1·collector-2·replica·store, 수집기 2, SSH 대상 5. 값은 읽어 출력하지 않음|
|서비스 상태|collector-1·2 /health 200(VPN 경유·VM 안), store·replica up, backup은 timer 방식(backup.timer active)|
|조회 캐시|collector·store 모두 cache_ttl 0|
|서버 디스크|각 VM 16G 여유, 사용 13~14%|
|부하 PC|Windows 11, Python 3.10.4, psutil 사용 가능, 측정 전 CPU 약 40%(브라우저 실행 중), C: 여유 7.5 GiB|
|회차 사이 확인|3회 모두 시작 전 healthy=True, PC 여유 7.4~7.5 GiB, 시리즈 뒤 healthy=True (series.log)|

## 사용한 스크립트 SHA-256

|파일|SHA-256|
|---|---|
|tools/school-capacity.py (제출 사본)|069628fe99c5b0ca1444a3a308cb2aae3670c617c9b1b27ea8dca2278cf5fd0f|
|tools/school-experiment.py (제출 사본)|4c477f05b2fb0c1ebff54d5c1fea1acc7616eff858c2b061564840b623ed8d49|
|app/sender.py (제출 사본)|05fb2d126a2d58320583b0623b808b010c3d0dc6b59547ef60c30b765721f38d|
|C:\auditlab-school-1211\tools\calc_runs.py (회차별 계산)|85870823954165f22f00706dca030f37896ceb8619f801b3c47203d6fc32578a|
|C:\auditlab-school-1211\tools\env_check.py|bb0b284c78a358a3af0d207bb03bacede2e2c322b5fd18c90f5c41e383e64ad5|
|C:\auditlab-school-1211\tools\health_check.py|135b782f4663e8572cb75875b3426510be423e7a79ddf96c0c19021ac6702d4d|
|C:\auditlab-school-1211\tools\run_series.py|03f6067db4515d2ef3ceb807c07ccb5b94bde86218147313666a75d5d4e6dbf2|

git 저장소가 아니라 커밋 해시는 없다.

## 실행 명령 (경로는 일반화)

`python -X utf8 tools\school-capacity.py --config <작업 폴더>\pki-vpc\client.json --step 240x300 --label vpc-final-r{1,2,3}` (run_series.py가 상태 확인 뒤 차례로 실행). 부하기는 4프로세스·160작업자, 쓰기:조회 1:3, 열린 고리(예정 시각 송출).
