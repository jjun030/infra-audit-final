# 외부 구성 요소

|이름|버전|라이선스|출처|
|---|---|---|---|
|CPython (Windows)|3.10.4|PSF License|https://www.python.org/downloads/release/python-3104/|
|CPython (Ubuntu VM)|3.12.3|PSF License|https://packages.ubuntu.com/noble/python3|
|SQLite|3.37.2 (Windows), VM은 Ubuntu 24.04 배포판|Public Domain|https://sqlite.org/copyright.html|
|psutil|7.0.0|BSD-3-Clause|https://pypi.org/project/psutil/7.0.0/|
|Pillow|9.3.0|HPND|https://pypi.org/project/Pillow/9.3.0/|
|iptables|Ubuntu 24.04 배포판|GPL-2.0-or-later|https://netfilter.org/projects/iptables/|
|OpenSSL|3.5.9|Apache-2.0|https://github.com/openssl/openssl|
|OpenSSH for Windows|9.5p2|BSD 계열|https://github.com/PowerShell/Win32-OpenSSH|
|Vim|9.2|Vim License|https://www.vim.org/|
|ufw|Ubuntu 24.04 배포판|GPL-3.0|https://launchpad.net/ufw|
|systemd|Ubuntu 24.04 배포판|LGPL-2.1-or-later|https://github.com/systemd/systemd|
|Terraform|1.9.8|BUSL-1.1|https://github.com/hashicorp/terraform/tree/v1.9.8|
|CloudStack Terraform Provider|0.5.0|Apache-2.0|https://registry.terraform.io/providers/cloudstack/cloudstack/0.5.0|
|TFLint|0.55.1|MPL-2.0 (일부 BUSL-1.1)|https://github.com/terraform-linters/tflint/tree/v0.55.1|
|aws-icons 패키지|3.3.0|MIT|https://github.com/MKAbuMattar/aws-icons|
|AWS Architecture Icons|aws-icons 3.3.0 수록본|AWS 제공, 아키텍처 다이어그램 용도 사용|https://aws.amazon.com/architecture/icons/|
|캡처 소스 / Go 런타임|과제 시작본|Go BSD-3-Clause 고지 동봉|tools/capture-src/GO-LICENSE.txt|
|Chrome 및 Windows 글꼴|설치본|각 공급사 사용 조건|https://www.google.com/chrome/|
|Playwright for Python (자동 복귀 시험용)|1.56.0 (Windows 실행기 설치 버전)|Apache-2.0|https://github.com/microsoft/playwright-python|
|Microsoft Edge (집 대시보드 캡처)|Windows 설치본|Microsoft 소프트웨어 사용 조건|https://www.microsoft.com/edge|
|Node.js (로컬 대시보드 자바스크립트 시험)|24.24.0|MIT 및 각 구성 요소 고지|https://nodejs.org/|
|Chromium (2026-12-06 보고서·구성도 재생성)|Playwright 번들 153|BSD-3-Clause 등|https://www.chromium.org/|
|Noto Sans Bold (PDF 부분 내장)|2.015|SIL OFL 1.1|https://github.com/notofonts/latin-greek-cyrillic|
|Carlito Bold (PDF 부분 내장)|1.103|SIL OFL 1.1|https://github.com/googlefonts/carlito|
|Noto Sans CJK HK Bold · KR Regular/Bold (PDF 부분 내장)|2.004 계열 (Ubuntu fonts-noto-cjk 20230817)|SIL OFL 1.1|https://github.com/notofonts/noto-cjk|
|Noto Sans/Serif CJK KR (2026-12-06 PDF·구성도 글꼴, PDF에 부분 내장)|Ubuntu fonts-noto-cjk 20230817|SIL OFL 1.1|https://github.com/notofonts/noto-cjk|
|Tesseract OCR + kor 학습 데이터 (2026-12-06 공개 전 글자 인식 검사)|Ubuntu 24.04 배포판(5.x)|Apache-2.0|https://github.com/tesseract-ocr/tesseract|
|python-docx (학교 양식 Word 보고서 편집)|1.2.0|MIT|https://github.com/python-openxml/python-docx|
|LibreOffice Writer (이번 PDF 변환)|26.8 개발판|MPL-2.0 등|https://www.libreoffice.org/about-us/licenses/|
|WebKitGTK (로컬 운영 콘솔 브라우저 검증)|2.54.3|LGPL 및 BSD 계열 구성 요소|https://webkitgtk.org/|
|FFmpeg (시연 MP4 변환·프레임 추출)|7.1.6|GPL-2.0-or-later (사용 빌드)|https://ffmpeg.org/|
|Poppler pdftoppm (PDF 페이지 이미지화)|Ubuntu 24.04 배포판|GPL-2.0-or-later|https://poppler.freedesktop.org/|

도구 바이너리, OS 패키지, 글꼴 파일은 재배포하지 않는다. ufw와 iptables는 GPL 프로그램을 VM에서 실행만 하므로 과제 코드에 전염되지 않는다. 구성도의 AWS 아이콘은 일반 리소스 표현용이며 이 과제는 AWS를 사용하지 않는다.

보고서와 부속 자료에 사용한 Noto Sans·Serif CJK, Noto Sans, Carlito의 저작권 고지와 SIL Open Font License 1.1 전문은 [PDF 글꼴 라이선스](docs/licenses/Noto-CJK-OFL.txt)에 동봉했다.

최종보고서 표지의 단국대학교 교표는 학생이 제공한 학교 제출 양식에서 가져왔다. Word에는 양식의 함초롬바탕·맑은 고딕을 지정했다. 제출용 PDF에는 Noto Serif CJK KR Bold 2.003과 Noto Sans CJK KR 2.004를 부분 내장했다.
