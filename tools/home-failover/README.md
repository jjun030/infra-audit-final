# 학교 VPN 단절 시 가정 내 보조 수집기로 전환하는 시험

2026-12-12에 사용한 키트의 lab.py와 app 폴더다. Windows 송신기, 학교 수집기 2대, 같은 Wi-Fi의 MacBook 보조 수집기와 저장소를 사용한다. Windows에는 기존 학교 VPC 클라이언트 설정과 CA가 필요하다. 두 기기에서 Python 3.10 이상을 사용하며 맥에는 openssl이 필요하다.

1. 양쪽에서 이 디렉터리를 열고 Windows의 학교 VPN을 끈다. 맥 터미널에서 `python3 -I lab.py lab`을 실행한 뒤 맥과 Windows의 Wi-Fi IPv4를 차례로 입력한다. 맥 창을 유지한다.
2. 생성된 PAIR-PRIVATE.json을 USB로 Windows에 전달한다. 학교 자격증명은 Windows에만 둔다.
3. Windows에서 `py -3 -I lab.py laptop --pair "PAIR 파일의 전체 경로"`를 실행한다. 기존 학교 client.json이 기본 위치와 다르면 `--school "기존 설정 경로"`를 추가한다.
4. 화면에 따라 VPN 해제 상태에서 맥 DB가 비어 있는지 확인하고, 학교 VPN 연결 후 정상 쓰기를 확인한다. VPN만 끊고 새 이벤트 5건을 전송한다. 맥 DB의 ID 일치 문구가 나온 후 VPN을 다시 연결해 학교 복구 쓰기를 확인한다.
5. RESULT.json과 맥의 SQLite 조회 결과를 대조하고 맥 서버는 Ctrl+C로 종료한다. 재시도는 별도의 맥 회차에서 진행한다.

송신기는 시험용으로 목적지별 인증 토큰과 TLS 컨텍스트를 선택한다. 02:33 실측 당시의 루트 app/sender.py와 수집기 선택·재시도·쿨다운 로직은 같다. [해당 회차 결과](../../evidence/home-failover/RESULT.json)
