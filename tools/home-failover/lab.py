"""Two-device VPN failover exercise. Only synthetic event IDs are used."""
import argparse
import contextlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "app"))
import service
from sender import Sender

PORT = 18443
STATE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "JY-VPN-Lab"
COUNT = 5

def save(path, body):
    temp = path.with_suffix(".writing")
    temp.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)

def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))

def check(condition, why):
    if not condition:
        raise ValueError(why)

def get_ip(value):
    ip = ipaddress.IPv4Address(value.strip())
    check(not (ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_link_local), "실제 LAN IPv4를 입력하세요.")
    return str(ip)

def certificates(folder, ip):
    exe = shutil.which("openssl")
    if not exe:
        for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            for sub in ("Git/usr/bin/openssl.exe","Programs/Git/usr/bin/openssl.exe","OpenSSL-Win64/bin/openssl.exe"):
                candidate = Path(os.environ.get(var, "")) / sub
                if candidate.is_file():
                    exe = str(candidate)
                    break
            if exe:
                break
    if not exe:
        raise ValueError("연구실 PC에 OpenSSL이 필요합니다. Git for Windows 또는 OpenSSL이 설치된 경우 해당 bin을 PATH에 추가하세요.")
    cfg = folder/"ssl.cnf"
    cfg.write_text(f"""[req]
prompt = no
distinguished_name = dn
[dn]
CN = JY Lab Test
[ca_ext]
basicConstraints=critical,CA:TRUE,pathlen:0
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid:always
[leaf_ext]
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid
subjectAltName=IP:{ip},IP:127.0.0.1
""", encoding="ascii")
    def run(args):
        result = subprocess.run([exe, *args], cwd=folder, capture_output=True)
        check(result.returncode == 0, "시험용 인증서 생성 실패. openssl version을 확인하세요.")
    run(["req","-new","-newkey","rsa:2048","-nodes","-sha256","-x509","-days","2","-config","ssl.cnf","-extensions","ca_ext","-subj","/CN=JY Test CA","-keyout","ca.key","-out","ca.pem"])
    run(["req","-new","-newkey","rsa:2048","-nodes","-sha256","-config","ssl.cnf","-subj","/CN=JY Test Server","-keyout","server.key","-out","server.csr"])
    run(["x509","-req","-in","server.csr","-CA","ca.pem","-CAkey","ca.key","-CAcreateserial","-days","1","-sha256","-extfile","ssl.cnf","-extensions","leaf_ext","-out","server.pem"])
    (folder/"ca.key").unlink()

class LabServer(service.Service):
    def verify_request(self, request, address):
        return address[0] == self.allowed_client

class ProofHandler(service.Handler):
    def do_GET(self):
        if self.path != "/lab-proof":
            return super().do_GET()
        s = self.server
        if not hmac.compare_digest(self.headers.get("Authorization",""), "Bearer "+s.proof_token):
            return self.send_body(403, service.pack({"error":"forbidden"}))
        with contextlib.closing(sqlite3.connect(s.db)) as db:
            rows = [(event_id,) for event_id, body in db.execute("SELECT id, body FROM events ORDER BY id")
                    if json.loads(body).get("session") == s.run_id]
        proof = dict(run=s.run_id, read_at=service.now(), source="research PC SQLite", ids=[r[0] for r in rows])
        save(s.proof_path, proof)
        return self.send_body(200, service.pack(proof))

def make_server(bind, port, cfg, folder, allowed, handler, run, proof):
    srv = LabServer((bind, port), handler)
    srv.allowed_client = allowed
    srv.cfg = cfg
    srv.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv.tls.minimum_version = ssl.TLSVersion.TLSv1_2
    srv.tls.load_cert_chain(folder/"server.pem",folder/"server.key")
    srv.client_tls = ssl.create_default_context(cafile=str(folder/"ca.pem"))
    srv.cached = None
    srv.cache_lock = threading.Lock()
    srv.store_health = {}
    srv.db, srv.run_id, srv.proof_token, srv.proof_path = str(folder/"events.db"),run,proof,folder/"lab-proof.json"
    return srv

def lab(ip, peer):
    run = "lab-"+secrets.token_hex(8)
    state = STATE/run
    state.mkdir(parents=True, mode=0o700)
    certificates(state, ip)
    public_write, internal_write, proof = [secrets.token_urlsafe(32) for _ in range(3)]
    db = str(state/"events.db")
    service.init_db(db)
    common = dict(cache_ttl=0, heartbeat_timeout=30)
    cfg_s = dict(common,role="store",db=db,write_token=internal_write,read_token=secrets.token_hex(32),backup_token=secrets.token_hex(32),replication_token=secrets.token_hex(32))
    with contextlib.ExitStack() as stack:
        store = stack.enter_context(make_server("127.0.0.1",0,cfg_s,state,"127.0.0.1",service.Handler,run,proof))
        cfg_c = dict(common,role="collector",store=f"https://127.0.0.1:{store.server_port}",write_token=public_write,read_token=secrets.token_hex(32),upstream_write=internal_write,upstream_read=cfg_s["read_token"])
        collector = stack.enter_context(make_server(ip,PORT,cfg_c,state,peer,ProofHandler,run,proof))
        pair = state/"PAIR-PRIVATE.json"
        save(pair,dict(run=run, ip=ip, port=PORT, ca=(state/"ca.pem").read_text(), write_token=public_write, proof_token=proof))
        print("연구실 PC 준비 완료. 이 창을 그대로 두세요.", flush=True)
        print("노트북에만 전달할 PAIR-PRIVATE.json:", pair, flush=True)
        print("노트북 전송 종료 후 이 창에서 Ctrl+C. 시험 결과 경로:", state/"lab-proof.json",flush=True)
        threading.Thread(target=store.serve_forever,daemon=True).start()
        stack.callback(store.shutdown)
        collector.serve_forever()

def tcp_up(url):
    target=urlsplit(url)
    try:
        with socket.create_connection((target.hostname,target.port or 443),timeout=2):
            return True
    except OSError:
        return False

def new_event(session):
    return dict(id="jy-"+secrets.token_hex(12),at=service.now(),session=session,action="test",result="ok")

def default_school():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home())/"DKU-InfraAudit"/"work"/"pki-vpc"/"client.json"

def laptop(pair_path, school_path, pause=input):
    pair=read(pair_path)
    run=pair["run"]
    check(re.fullmatch(r"lab-[0-9a-f]{16}",run), "페어링 파일의 회차 이름이 잘못되었습니다.")
    ip=str(ipaddress.IPv4Address(pair["ip"]))
    lab_url=f"https://{ip}:{int(pair['port'])}"
    lab_tls=ssl.create_default_context(cadata=pair["ca"])
    dest=STATE/(run+"-laptop")
    dest.mkdir(parents=True,mode=0o700,exist_ok=False)
    result=dest/"RESULT.json"
    report=dict(run=run,scope="laptop VPN disconnected; school VPC and a separate LAN PC; synthetic writes",passed=False,events=[],checks={})
    steps=report["checks"]
    print("이 노트북에서만 학교 설정을 읽습니다. 결과 파일:",result,flush=True)
    try:
        sc=read(school_path)
        check(sc.get("layout",{}).get("stack")=="vpc","최종 VPC용 client.json을 선택하세요.")
        endpoints=[sc["collectors"][n].rstrip("/") for n in ("collector-1","collector-2")]
        check(all(urlsplit(u).scheme=="https" for u in endpoints) and len(set([*endpoints,lab_url]))==3,"대상 주소 또는 포트가 겹칩니다.")
        ca=Path(sc["ca"])
        if not ca.is_absolute():
            ca=Path(school_path).parent/ca
        check(ca.is_file(),"학교 CA 파일을 찾지 못했습니다. 원래 배포에 사용한 노트북의 client.json과 ca.pem 위치를 확인하세요.")
        sender=Sender(str(dest/"spool.db"),[*endpoints,lab_url],sc["write_token"],str(ca),retain=True)
        sender.endpoint_credentials[lab_url]=(pair["write_token"],lab_tls)
        def school_ok(stage):
            states=[tcp_up(u) for u in endpoints]
            steps[stage]=dict(utc=service.now(),tcp=states)
            return states
        def one_school(stage):
            item=new_event(run+"-"+stage)
            status,data=service.request(endpoints[0]+"/events","POST",sc["write_token"],item,context=sender.tls)
            check(status in (200,201) and data.get("id")==item["id"],"학교 정상 쓰기를 확인할 수 없습니다.")
            steps[stage]=dict(utc=service.now(),id=item["id"],ack=True)
        def ensure_lab():
            status,body=service.request(lab_url+"/lab-proof","GET",pair["proof_token"],context=lab_tls,timeout=4)
            check(status==200 and body.get("run")==run,"연구실 PC 증빙 응답을 확인할 수 없습니다.")
            return body
        pause("[1] 노트북 VPN을 끈 상태에서 Enter (연구실 PC가 실행 중이어야 함): ")
        check(not ensure_lab()["ids"],"같은 회차의 데이터가 이미 있습니다.")
        print("VPN OFF 상태에서 연구실 PC의 인증된 HTTPS 및 DB 읽기 성공.",flush=True)
        pause("[2] 노트북에서 학교 VPN을 연결하고 CONNECTED 확인 후 Enter: ")
        check(all(school_ok("connected_tcp_before")),"학교 두 수집기에 모두 연결되지 않습니다. VPN과 기존 학교 VM 상태를 확인하세요.")
        one_school("baseline")
        print("학교 정상 쓰기 성공.",flush=True)
        pause("[3] 노트북 OpenVPN만 끊고 DISCONNECTED 확인 후 Enter. LAN 연결은 유지: ")
        check(not any(school_ok("down_before")),"학교 수집기 중 접속 가능한 경로가 있습니다. 이 조건에서는 VPN 단절 증거를 만들 수 없습니다.")
        ensure_lab()
        print("학교 두 포트 연결 불가, 연구실 PC 연결 가능. 새 이벤트 전송 중.",flush=True)
        ids=[]
        for index in range(COUNT):
            item=new_event(run)
            while sender.first_choice(item["id"])!=0:
                item=new_event(run)
            ids.append(item["id"])
            check(sender.enqueue(item)["kept"],"스풀 저장 실패")
            ok,attempts=sender.deliver(item)
            to_lab=ok and sender.last_endpoint==lab_url
            report["events"].append(dict(id=item["id"],made=item["at"],reply_at=service.now(),attempts=attempts,ack_lab=to_lab))
            check(to_lab and (index!=0 or attempts==3),"학교 우선 자동 전환을 증명하지 못했습니다.")
        proof=ensure_lab()
        report["lab_db_before_reconnect"]=proof
        check(sorted(ids)==sorted(proof["ids"]),"연구실 DB의 ID가 전송 ID와 일치하지 않습니다.")
        check(not any(school_ok("down_after_db_read")),"DB 검증 중에 학교 경로가 열렸습니다.")
        save(result,report)
        print(f"VPN 복구 전 연구실 PC에서 {COUNT}/{COUNT} ACK 및 SQLite ID 일치.",flush=True)
        pause("[4] 이제 학교 VPN을 다시 연결하고 CONNECTED 확인 후 Enter: ")
        check(all(school_ok("connected_tcp_after")),"학교 연결 복구를 확인하지 못했습니다.")
        one_school("recovery")
        report["passed"]=True
    except BaseException as exc:
        report["failure_type"]=type(exc).__name__
        raise
    finally:
        save(result,report)
        print("검산 결과:", "PASS" if report["passed"] else "INCOMPLETE", result,flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("device", choices=["lab","laptop"])
    parser.add_argument("--ip")
    parser.add_argument("--peer")
    parser.add_argument("--pair",type=Path)
    parser.add_argument("--school",type=Path,default=default_school())
    a=parser.parse_args()
    try:
        if a.device=="lab":
            host_ip = get_ip(a.ip or input("연구실 PC의 IPv4: "))
            peer_ip = get_ip(a.peer or input("노트북의 LAN IPv4: "))
            check(host_ip != peer_ip, "두 기기의 LAN 주소가 서로 달라야 합니다.")
            lab(host_ip, peer_ip)
        else:
            p=a.pair or Path(input("PAIR-PRIVATE.json의 전체 경로 (따옴표 허용): ").strip().strip('"'))
            laptop(p,a.school)
    except KeyboardInterrupt:
        print("작업을 종료했습니다.")
        raise SystemExit(130)
    except (ValueError,KeyError,OSError,sqlite3.Error) as e:
        if isinstance(e,FileExistsError):
            print("이 회차는 이미 실행했습니다. 연구실 PC 프로그램을 재시작하고 새 PAIR 파일로 다시 시작하세요.")
        elif isinstance(e,FileNotFoundError):
            print("필요 파일을 찾지 못했습니다. PAIR 경로, 학교 client.json과 ca.pem을 확인하세요.")
        else:
            print("중단:",type(e).__name__,str(e))
        raise SystemExit(1)
