"""Architecture and workflow figures in AWS Architecture Icons style.

Writes editable SVG + HTML sources next to the PNG files. Only what is actually deployed is drawn.
  python -I diagrams.py ICON_DIR OUT_DIR BROWSER_PROFILE
"""
import base64
import os
import subprocess
import sys
from html import escape
from pathlib import Path

icons, out, profile = Path(sys.argv[1]), Path(sys.argv[2]).resolve(), Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
# AUDITLAB_CHROME overrides the browser (e.g. Chromium on Linux); the Windows Chrome path stays the default.
CHROME = os.environ.get("AUDITLAB_CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
SANDBOX = [] if os.name == "nt" else ["--no-sandbox"]  # Chromium as root in a Linux container
COLOR = dict(cloud="#232F3E", region="#00A4A6", vpc="#8C4FFF", public="#7AA116", sg="#DD344C",
             server="#ED7100", outside="#7D8998", private="#147EBA")


class Figure:
    def __init__(self, title, width, height):
        self.w, self.h, self.boxes, self.lines, self.nodes, self.notes = width, height, [], [], [], []
        self.boxes.append(f'<text x="28" y="40" font-size="26" font-weight="700">{escape(title)}</text>')

    def group(self, x, y, w, h, label, kind, dashed=False, low=False):
        dash = ' stroke-dasharray="8 5"' if dashed else ""
        c = COLOR[kind]
        fill = {"public": "#F2F6E8", "private": "#E6F2F8"}.get(kind, "none")
        self.boxes.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{c}" stroke-width="2"{dash}/>'
                          f'<text x="{x + 10}" y="{y + h - 8 if low else y + 23}" font-size="16" font-weight="700" fill="{c}">{escape(label)}</text>')

    def icon(self, x, y, name, *labels):
        data = base64.b64encode((icons / "resource" / f"{name}.svg").read_bytes()).decode()
        parts = [f'<image x="{x - 32}" y="{y - 32}" width="64" height="64" href="data:image/svg+xml;base64,{data}"/>']
        for i, label in enumerate(labels):
            weight = 700 if i == 0 else 400
            parts.append(f'<text x="{x}" y="{y + 54 + i * 20}" font-size="16" font-weight="{weight}" '
                         f'text-anchor="middle">{escape(label)}</text>')
        self.nodes.append("".join(parts))

    def arrow(self, number, points, at=None, dashed=False):
        dash = ' stroke-dasharray="7 5"' if dashed else ""
        path = " ".join(f"{x},{y}" for x, y in points)
        self.lines.append(f'<polyline points="{path}" fill="none" stroke="#232F3E" stroke-width="2"{dash} marker-end="url(#tip)"/>')
        if number:
            (ax, ay), (bx, by) = points[0], points[1]
            x, y = at or ((ax + bx) / 2, (ay + by) / 2)
            self.notes.append(f'<circle cx="{x}" cy="{y}" r="14" fill="#232F3E"/><text x="{x}" y="{y + 6}" font-size="16" '
                              f'font-weight="700" fill="#fff" text-anchor="middle">{number}</text>')

    def legend(self, y, items, columns=2):
        rows = (len(items) + 1) // columns
        for i, text in enumerate(items):
            x = 40 + (i // rows) * ((self.w - 60) // columns)
            top = y + (i % rows) * 30
            self.notes.append(f'<circle cx="{x}" cy="{top - 5}" r="12" fill="#232F3E"/><text x="{x}" y="{top}" font-size="14" '
                              f'fill="#fff" text-anchor="middle">{i + 1}</text><text x="{x + 22}" y="{top}" font-size="17">{escape(text)}</text>')

    def scope(self, y, spans):
        for x1, x2, label, kind in spans:
            c = COLOR[kind]
            self.notes.append(f'<path d="M{x1},{y - 8} v16 M{x1},{y} H{x2} M{x2},{y - 8} v16" stroke="{c}" stroke-width="3" fill="none"/>'
                              f'<text x="{(x1 + x2) / 2}" y="{y + 27}" font-size="16" font-weight="700" fill="{c}" text-anchor="middle">{escape(label)}</text>')

    def save(self, name):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}" '
               f'font-family="Malgun Gothic, Noto Sans CJK KR, sans-serif" fill="#232F3E"><defs><marker id="tip" viewBox="0 0 10 10" refX="9" refY="5" '
               f'markerWidth="8" markerHeight="8" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#232F3E"/></marker></defs>'
               f'<rect width="100%" height="100%" fill="#fff"/>{chr(10).join(self.boxes + self.lines + self.nodes + self.notes)}</svg>')
        (out / f"{name}.svg").write_text(svg, encoding="utf-8")
        page = out / f"{name}.html"
        page.write_text(f'<!doctype html><meta charset="utf-8"><title>{name}</title><body style="margin:0;overflow:hidden">{svg}</body>',
                        encoding="utf-8")
        png = out / f"{name}.png"
        subprocess.run([CHROME, *SANDBOX, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                        "--force-device-scale-factor=2", f"--window-size={self.w},{self.h}", f"--screenshot={png}",
                        page.as_uri()], capture_output=True, timeout=90)
        print(name, png.exists())


f = Figure("감사 로그 인프라 구성도 (최종: VPC)", 1500, 1150)
f.group(30, 70, 330, 760, "운영자 PC (온프레미스)", "outside")
f.icon(105, 160, "User", "운영자")
f.icon(275, 160, "Document", "Terraform", "변수·plan")
f.icon(105, 365, "Client", "AI 에이전트", "송신기")
f.icon(275, 365, "Disk", "디스크 스풀")
f.group(405, 70, 185, 760, "학교 VPN", "outside", True)
f.icon(497, 365, "Server", "VPN 서버", "출발지 NAT")
f.group(625, 70, 850, 760, "DKU Cloud (CloudStack)", "cloud")
f.group(645, 105, 815, 710, "Zone: DKU", "region", True)
f.group(665, 140, 780, 660, "VPC 172.30.0.0/16", "vpc")
f.icon(722, 430, "Firewall", "VPC 라우터", "공인 IP 2", "포트 포워딩")
f.group(790, 180, 255, 590, "app tier .1.0/24", "public")
f.group(800, 215, 235, 545, "ACL: 22·8443←VPN", "sg", True)
for top, n in ((255, 1), (520, 2)):
    f.group(815, top, 205, 200, "Small", "server")
    f.icon(917, top + 90, "GenericApplication", f"수집기 {n}", "TLS·검사", "조회 캐시 0초(기본)")
f.group(1060, 180, 370, 590, "data tier .2.0/24", "private")
f.group(1070, 215, 350, 545, "ACL: 22←VPN, 9443←app", "sg", True)
f.group(1085, 255, 155, 200, "Small", "server")
f.icon(1162, 345, "Database", "주 저장소", "SQLite WAL")
f.group(1255, 255, 155, 200, "Small", "server")
f.icon(1332, 345, "Database", "복제본", "SQLite WAL")
f.group(1085, 520, 325, 200, "Small", "server")
f.icon(1247, 610, "Database", "증분 백업", "30초 주기")
f.arrow(1, [(139, 365), (241, 365)])
f.arrow(2, [(309, 365), (463, 365)])
f.arrow(3, [(531, 365), (688, 420)], at=(605, 390))
f.arrow(4, [(756, 415), (883, 345)], at=(820, 380))
f.arrow(4, [(756, 445), (795, 445), (795, 625), (883, 625)], at=(795, 540))
f.arrow(5, [(951, 345), (1128, 345)], at=(1040, 345))
f.arrow(5, [(951, 600), (1050, 600), (1050, 360), (1128, 360)], at=(1050, 480))
f.arrow(6, [(951, 325), (1035, 325), (1035, 168), (1332, 168), (1332, 311)], at=(1290, 168), dashed=True)
f.arrow(7, [(1196, 340), (1298, 340)], at=(1247, 340))
f.arrow(None, [(1298, 352), (1196, 352)])
f.arrow(8, [(1162, 428), (1222, 576)], at=(1186, 490), dashed=True)
f.arrow(8, [(1332, 428), (1272, 576)], at=(1308, 490), dashed=True)
f.arrow(9, [(309, 160), (497, 160), (497, 328)], at=(420, 160), dashed=True)
f.scope(870, [(30, 360, "우리가 통제 (PC)", "public"), (405, 590, "학교 위탁", "outside"),
              (625, 1475, "우리가 통제 (VPC·ACL·VM·앱) / 물리·하이퍼바이저는 학교 위탁", "public")])
f.legend(945, ["전송 전에 이벤트를 스풀에 먼저 기록", "TLS와 쓰기·조회 토큰으로 요청",
               "VPN 출구 주소만 ACL 통과, 공인 IP 포트 포워딩", "ID 해시로 첫 수집기(1·2) 선택, 실패 시 같은 ID로 다른 쪽",
               "app tier → data tier 9443만 허용, 주 저장소에 기록", "주 저장소 실패 시 복제본에 기록",
               "두 저장소가 1초마다 새 행을 서로 복제", "30초마다 새 행만 백업, 확인 뒤 스풀 해제",
               "Terraform은 API로, 앱 배포는 VPN·SSH(포트 포워딩)로"])
f.save("architecture")


def flow(name, title, groups, steps, arrows, legend, scope, notes=()):
    fig = Figure(title, 1500, 680)
    for g in groups:
        fig.group(*g)
    for x, y, text, color in notes:  # extra one-line notes inside a group (e.g. how the load was sent)
        fig.boxes.append(f'<text x="{x}" y="{y}" font-size="20" font-weight="700" fill="{color}">{escape(text)}</text>')
    for s in steps:
        fig.icon(*s)
    for a in arrows:
        fig.arrow(*a)
    fig.scope(440, scope)
    fig.legend(515, legend)
    fig.save(name)


flow("flow-request", "요청 처리 흐름",
     [(30, 70, 420, 330, "운영자 PC", "outside"), (475, 70, 160, 330, "학교 VPN", "outside", True),
      (660, 70, 810, 330, "DKU Cloud", "cloud"), (690, 110, 750, 270, "VPC: app·data tier", "vpc")],
     [(120, 220, "Client", "에이전트"), (330, 220, "Disk", "스풀"), (555, 220, "Server", "NAT"),
      (830, 180, "GenericApplication", "수집기 1"), (830, 305, "GenericApplication", "수집기 2"),
      (1300, 175, "Database", "주 저장소"), (1300, 305, "Database", "복제본")],
     [(1, [(154, 220), (296, 220)]), (2, [(364, 220), (521, 220)]), (3, [(589, 215), (796, 180)]),
      (3, [(589, 232), (796, 305)]), (4, [(772, 160), (772, 290)], (748, 225), True), (5, [(864, 178), (1266, 175)]),
      (5, [(864, 298), (1266, 188)], (1000, 261)), (6, [(1300, 143), (1300, 95), (330, 95), (330, 188)], (900, 95), True),
      (7, [(864, 318), (1266, 312)], (1180, 314), True), (7, [(864, 196), (1266, 298)], (1150, 270), True)],
     ["작업명·결과·시각·ID만 스풀에 기록", "VPN을 거쳐 TLS로 전송", "ID 해시로 고른 첫 수집기가 토큰·필드 검사",
      "1초 안에 실패하면 송신기가 같은 ID로 다른 수집기에", "ID 기준으로 한 번만 저장", "백업까지 확인되면 스풀에서 삭제",
      "주 저장소 실패 시 두 수집기 모두 복제본에 저장(점선 2개)"],
     [(30, 450, "우리가 통제", "public"), (475, 635, "학교 위탁", "outside"), (660, 1470, "우리가 통제 (VM·앱)", "public")])

flow("flow-deploy-shared", "배포 흐름 (이전 구성: Shared Network, collector_count)",
     [(30, 70, 890, 330, "운영자 PC", "outside"), (960, 70, 510, 330, "DKU Cloud", "cloud"),
      (990, 110, 450, 270, "Shared Network", "public")],
     [(120, 220, "Document", "변수 수정", "Vim"), (310, 220, "Gear", "코드 검사", "fmt·TFLint"),
      (500, 220, "Shield", "plan·정책", "대상·건수"), (700, 220, "User", "사람 승인"),
      (1090, 220, "Server", "VM 생성", "cloud-init"), (1330, 220, "GenericApplication", "앱 배포", "TLS 검증")],
     [(1, [(154, 220), (276, 220)]), (2, [(344, 220), (466, 220)]), (3, [(534, 220), (666, 220)]),
      (4, [(734, 220), (1056, 220)]), (5, [(1124, 220), (1296, 220)]),
      (6, [(1330, 188), (1330, 95), (500, 95), (500, 188)], (820, 95), True)],
     ["school.tfvars의 collector_count 1→2", "fmt·validate·TFLint 통과", "주소·건수·zone·network 검사 후 승인",
      "저장된 plan만 해시 확인 후 apply (1 add)", "SSH로 앱·인증서·방화벽 설치", "health·쓰기·조회 확인 후 No changes"],
     [(30, 920, "우리가 통제", "public"), (960, 1470, "자원은 학교 위탁, 설정은 우리가 통제", "outside")])

flow("flow-deploy", "배포 흐름 (최종: VPC, tier 2개·VM 역할 5개)",
     [(30, 70, 890, 330, "운영자 PC", "outside"), (960, 70, 510, 330, "DKU Cloud", "cloud"),
      (990, 110, 450, 270, "VPC: app·data tier", "vpc")],
     [(120, 220, "Document", "terraform/vpc", "tier 2·역할 5"), (310, 220, "Gear", "코드 검사", "fmt·TFLint"),
      (500, 220, "Shield", "plan·정책", "16개 자원"), (700, 220, "User", "운영자 apply", "ACL·포워딩"),
      (1090, 220, "Server", "VPC·VM 5대", "cloud-init"), (1330, 220, "GenericApplication", "앱·복원", "deploy_vpc")],
     [(1, [(154, 220), (276, 220)]), (2, [(344, 220), (466, 220)]), (3, [(534, 220), (666, 220)]),
      (4, [(734, 220), (1056, 220)]), (5, [(1124, 220), (1296, 220)]),
      (6, [(1330, 188), (1330, 95), (500, 95), (500, 188)], (820, 95), True)],
     ["main.tf locals: tier 2개, VM 역할 5개(변수 아님)", "fmt·validate·TFLint 통과",
      "plan-policy-vpc: 범위·크기·인바운드·포트", "운영자가 plan을 읽고 직접 apply",
      "운영자가 VM 방화벽 적용, 앱·복제·백업 설치", "쓰기·조회·ID·접근 경로 확인 후 No changes"],
     [(30, 920, "우리가 통제", "public"), (960, 1470, "VPC·ACL·VM은 코드로 통제, 하드웨어는 학교 위탁", "outside")])

# Failure response (2026-12-07): one lane per real procedure, so the two restores are not drawn as one.
r = Figure("장애 대응 흐름 (최종 VPC)", 1500, 1010)
r.group(30, 70, 440, 680, "운영자 PC", "outside")
r.group(540, 70, 930, 680, "DKU Cloud", "cloud")
r.group(560, 105, 890, 630, "VPC: app·data tier", "vpc")
for y, label in ((128, "A. 수집기 1곳 장애 (S1)"), (348, "B. 저장소 2곳 동시 유실 (§5.6 실험 3회)"),
                 (568, "C. VPC 전체 삭제·재생성 (§5.7, 2026-12-01)")):
    r.boxes.append(f'<text x="48" y="{y}" font-size="16" font-weight="700" fill="#DD344C">{escape(label)}</text>')
for y in (318, 538):
    r.boxes.append(f'<line x1="40" y1="{y}" x2="1460" y2="{y}" stroke="#7D8998" stroke-width="1.5" stroke-dasharray="6 6"/>')
# A
r.icon(150, 205, "Client", "에이전트")
r.icon(350, 205, "Disk", "스풀", "보낼 때까지 보관")
r.icon(700, 205, "Alert", "수집기 장애")
r.icon(950, 205, "GenericApplication", "다른 수집기")
r.icon(1250, 205, "Database", "주 저장소", "(실패 시 복제본)")
r.arrow(1, [(384, 190), (666, 190)], (520, 190), True)
r.arrow(2, [(384, 222), (560, 222), (560, 296), (870, 296), (870, 222), (916, 214)], (715, 296))
r.arrow(3, [(984, 205), (1216, 205)])
# B: dedicated backup VM -> stream through the operator PC -> primary store
r.icon(250, 425, "DataStream", "복원 스트림", "gzip, 저장 안 함")
r.icon(700, 425, "Database", "전용 백업 VM", "30초 증분 사본")
r.icon(1000, 425, "Database", "주 저장소", "복원")
r.icon(1300, 425, "Database", "복제본", "복원 뒤 합류")
r.arrow(4, [(666, 425), (284, 425)], (480, 425))
r.arrow(5, [(284, 452), (600, 452), (600, 520), (860, 520), (860, 452), (966, 438)], (730, 520))
r.arrow(6, [(384, 238), (500, 238), (500, 368), (940, 368), (980, 392)], (500, 310), True)
r.arrow(7, [(1034, 425), (1266, 425)])
# C: DB copy kept on the PC before destroy -> new VPC -> primary store
r.icon(250, 645, "Database", "DB 사본(PC)", "삭제 전 보관·ID 대조")
r.icon(700, 645, "Database", "삭제 전 주 저장소", "243,031행")
r.icon(950, 645, "Server", "VPC 재생성", "plan·apply(본인)")
r.icon(1250, 645, "Database", "새 주 저장소", "복원 27.9초")
r.arrow(8, [(666, 645), (284, 645)], (480, 645))
r.arrow(9, [(734, 645), (916, 645)], (825, 645), True)
r.arrow(10, [(284, 672), (600, 672), (600, 728), (1100, 728), (1100, 672), (1216, 658)], (850, 728))
r.scope(790, [(30, 470, "우리가 통제 (PC)", "public"), (540, 1470, "우리가 통제 (VPC·VM·앱) / 물리 장애는 학교 위탁", "public")])
r.legend(860, ["연결 실패·1초 초과 감지, 이벤트는 스풀에 남음", "같은 ID로 다른 수집기에 재전송",
               "ID 기준 한 번만 저장, 주 저장소 실패 시 복제본", "백업 VM의 사본을 SSH로 PC까지 스트림",
               "PC를 거쳐 주 저장소에 바로 설치(끊기면 설치 안 함)", "백업 뒤 이벤트는 스풀에서 8병렬 재전송",
               "복제본은 복원 뒤 합류, 누락·중복 0 확인", "삭제 전 DB를 PC로 복사, 무결성·ID 확인",
               "운영자가 plan을 읽고 삭제·재생성", "PC의 사본을 새 주 저장소에 복원, ID 대조"], columns=2)
r.save("flow-response")

# S2 (2026-12-07, corrected 2026-12-08): the real order of the surge experiment, from §7, §9.2 and §9.4. It is a
# closed loop (each worker sends its next request when the previous one ends): normal 480 requests with 4 workers,
# surge 4,800 with 40, five runs per configuration from the loadgen inside the school network. The fixed-rate 240 RPS
# runs (§9.10 earlier layout, §5.6 final VPC) are separate runs and are only named here, not drawn as this experiment.
flow("flow-s2", "부하 급증 대응 흐름 (S2: 이전 구성, 학교망 내부 부하기)",
     [(30, 70, 1440, 330, "DKU Cloud: 학교망 내부 auditlab-loadgen → 수집기 → 저장소 (이전 Shared Network, 수집기 2·저장소 1)", "cloud")],
     [(120, 220, "Users", "급증 4,800건", "동시 작업자 40"), (330, 220, "Metrics", "병목 관측", "저장소 CPU 100%"),
      (540, 220, "MagnifyingGlass", "원인", "/summary 전체 스캔"), (750, 220, "Gear", "조치", "totals 한 행만 읽기"),
      (960, 220, "Metrics", "재측정(1대)", "396 RPS·오류 1.85%"), (1170, 220, "Servers", "수집기 2대", "499 RPS·오류 0.35%"),
      (1380, 220, "DataTable", "판정", "누락·중복 0")],
     [(1, [(154, 220), (296, 220)]), (2, [(364, 220), (506, 220)]), (3, [(574, 220), (716, 220)]),
      (4, [(784, 220), (926, 220)]), (5, [(994, 220), (1136, 220)]), (6, [(1204, 220), (1346, 220)]),
      (7, [(1380, 188), (1380, 105), (330, 105), (330, 188)], (860, 105), True)],
     ["급증 = 정상 480건·작업자 4의 10배: 4,800건·작업자 40", "수정 전: 수집기 1→2대에도 121→119 RPS, 저장소 CPU 100%",
      "조회마다 이벤트 전체를 세어 행 수에 비례해 느려짐", "트리거로 갱신하는 totals 한 행을 읽도록 수정",
      "병목이 수집기 CPU로 이동: 1대 396 RPS, 오류 1.85%", "2대로 늘려 499 RPS, 오류 0.35% (p95 213→361ms)",
      "다음 병목은 1초 제한·저장소 쓰기, 캐시 2초는 비교 실험만"],
     [(30, 1470, "§7·§9.2·§9.4 실측: 학교망 내부 부하기, 구성별 5회 중앙값", "outside")],
     notes=[(48, 326, "학교망 내부 부하기로 급증을 수집기 1대·2대 구성별 5회 비교 (정상 480건·작업자 4는 PC·VPN, §9.3)", "#232F3E"),
            (48, 356, "요청이 끝나면 다음 요청을 보내는 닫힌 고리. 위 RPS는 이 방식의 결과", "#232F3E"),
            (48, 386, "240 RPS 고정 송출 시험은 별도 회차: 이전 3대 구성 §9.10, 최종 VPC 1분 1회 §5.6", "#DD344C")])


# 2026-12-09: entry paths. Left = the school deployment as built (one entry path, read from terraform/vpc and §6.1);
# right = the local model of tools/two-path-test.py (two paths that fail separately). No new school resource.
f = Figure("외부 송신기의 진입 경로: 학교 구성(설정 대조) vs 로컬 모의(2026-12-09)", 1500, 860)
f.group(30, 70, 700, 560, "학교 구성 (실측 VPC, 진입 경로 1개)", "cloud")
f.icon(95, 330, "Client", "송신기", "운영자 PC")
f.group(165, 120, 380, 330, "공유 장애점: 끊기면 두 수집기 모두 불통", "sg", True)
f.icon(250, 330, "Server", "학교 VPN 서버", "NAT 출구 /32")
f.icon(420, 330, "Firewall", "VPC 가상 라우터", "app 공인 IP 1개")
f.group(560, 160, 155, 420, "app tier", "public")
f.icon(637, 250, "GenericApplication", "수집기 1", ":8443")
f.icon(637, 460, "GenericApplication", "수집기 2", ":8444")
f.arrow(1, [(129, 330), (216, 330)])
f.arrow(2, [(284, 330), (386, 330)])
f.arrow(3, [(454, 320), (603, 250)], at=(530, 280))
f.arrow(3, [(454, 340), (603, 460)], at=(530, 405))
f.notes.append('<text x="50" y="560" font-size="17" fill="#DD344C" font-weight="700">VPN 밖 진입로 없음: 실습망은 VPN 안에서만 닿고,</text>'
               '<text x="50" y="584" font-size="17" fill="#DD344C" font-weight="700">공인 IP·포트를 늘려도 같은 VPN·라우터 뒤 (학교 자원 변경 없음)</text>'
               '<text x="50" y="608" font-size="17" fill="#DD344C">송신 PC와 그 인터넷 회선도 두 수집기 경로가 함께 씀</text>')
f.group(770, 70, 700, 560, "로컬 모의 (PC 한 대, 독립 경로 2개)", "outside")
f.icon(835, 330, "Client", "같은 송신기", "app/sender.py")
f.group(930, 130, 180, 170, "경로 A", "public", True)
f.icon(1020, 200, "Server", "중계 프로세스 A", "따로 차단")
f.group(930, 360, 180, 170, "경로 B", "public", True)
f.icon(1020, 430, "Server", "중계 프로세스 B", "따로 차단")
f.icon(1215, 200, "GenericApplication", "수집기 a")
f.icon(1215, 430, "GenericApplication", "수집기 b")
f.icon(1385, 315, "Database", "저장소", "(두 경로 공유)")
f.arrow(4, [(869, 320), (986, 210)], at=(920, 255))
f.arrow(4, [(869, 340), (986, 425)], at=(920, 390))
f.arrow(None, [(1054, 200), (1181, 200)])
f.arrow(None, [(1054, 430), (1181, 430)])
f.arrow(5, [(1249, 205), (1351, 300)], at=(1300, 245))
f.arrow(5, [(1249, 425), (1351, 330)], at=(1300, 385))
f.notes.append('<text x="790" y="584" font-size="17" fill="#7D8998" font-weight="700">함께 쓰는 것: 송신 PC·디스크 스풀, 한 OS의 loopback, 저장소</text>')
f.scope(680, [(30, 730, "학교: 설정 대조와 기존 실측(§6.1, §8.7)", "cloud"), (770, 1470, "로컬 모의: tools/two-path-test.py (§8.8)", "outside")])
f.legend(760, ["스풀에 먼저 기록한 뒤 전송", "학교 VPN 경유(출발지 NAT)", "같은 공인 IP의 포트 8443·8444로 포워딩",
               "ID 해시 순서, 실패한 경로는 5초 동안 맨 뒤(경로 쿨다운)", "수집기가 저장소에 기록한 뒤 ACK"])
f.save("entry-paths")
