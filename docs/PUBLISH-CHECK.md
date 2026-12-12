# 공개 전 제출본 검사

## 최종 제출 ZIP과 현재 VPC 자료 대조

수정한 ZIP을 새 폴더에 압축 해제하고 그 폴더에서 PowerShell을 연다. 자원 삭제 후에는 정리 도구가 출력한 private-reference 폴더를 대조 기준으로 사용한다. 이 폴더는 학생 PC에 보관한 삭제 전 terraform/vpc 상태 사본을 담고 있다. 등록한 API 키·VPC 설정·역할별 토큰과 SSH 키는 기존 개인 보관 위치에서 읽는다. 이 과정은 학교 접속이나 자원 변경 없이 실행된다.

~~~powershell
$zip = Read-Host '제출할 ZIP의 전체 경로'
$live = Read-Host '정리 도구가 표시한 private-reference 폴더 전체 경로'
$check = Join-Path $env:TEMP ('auditlab-check-' + [guid]::NewGuid().ToString('N'))
python -I .\tools\school\package.py "$live" "$check" --verify "$zip" --require-exact
$LASTEXITCODE
Get-FileHash -Algorithm SHA256 -LiteralPath "$zip"
Get-ChildItem -LiteralPath "$check" -Filter 'PC-CHECK-*.json'
~~~

종료 코드 0과 상태 pass는 검증한 ZIP 바이트에서 확보한 대조값이 발견되지 않았다는 뜻이다. 1은 파일·비밀값 등 검사 문제, 2는 대조 원본 불충분이다. 오류 시 마지막 화면의 원본별 상태를 확인한다. 확인서는 ZIP 외부에 두고 ZIP 해시가 같은지 확인한다. ZIP에 다시 넣으면 해시가 달라진다.

MP4 프레임을 검사하려면 먼저 FFmpeg를 PATH에 설치한다. 이미지·MP4·PDF 글자는 동일한 ZIP에서 새로 푼 프로젝트 루트에서 별도 대조한다. 아래에서 원시 OCR은 개인 임시 폴더에 둔다. summary의 exact_values, 파일/프레임/페이지 수, findings를 직접 확인하고 단순 해시·실행 ID와 실제 일치를 구분한다. 해시가 바뀐 ZIP은 그 ZIP을 대상으로 다시 확인한다.

~~~powershell
& .\tools\ocr-scan.ps1 -Root (Get-Location).Path -Out "$check\ocr-private.json"
python -I .\tools\ocr-findings.py "$check\ocr-private.json" "$check\ocr-summary.json" "$live"
~~~
