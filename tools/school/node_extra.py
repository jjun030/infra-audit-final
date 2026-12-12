"""Read-only views of one assignment VM for optional report figures."""
import sys
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

view, role = sys.argv[1], sys.argv[2]
COUNT = ("import sqlite3; db=sqlite3.connect('file:/var/lib/infra-audit/events.db?mode=ro',uri=True); "
         "print('rows, distinct ids =', db.execute('select count(*), count(distinct id) from events').fetchone()); "
         "print('journal_mode =', db.execute('pragma journal_mode').fetchone()[0])")
VIEWS = {
    "journal": [("sudo", "journalctl", "-u", "infra-audit", "-n", "25", "--no-pager")],
    "unit": [("systemctl", "cat", "infra-audit")],
    "files": [("ls", "-l", "/opt/infra-audit"), ("ls", "-l", "/etc/infra-audit"), ("cloud-init", "status"),
              ("uname", "-sr"), ("python3", "--version")],
    "tls": [("openssl", "x509", "-in", "/etc/infra-audit/tls.pem", "-noout", "-subject", "-issuer", "-dates",
             "-ext", "subjectAltName,extendedKeyUsage")],
    "sshd": [("sudo", "sh", "-c", "sshd -T | grep -E '^(passwordauthentication|permitrootlogin|pubkeyauthentication) '")],
    "db": [("sudo", "python3", "-c", COUNT)],
}
ips = nodes.addresses()
print(f"[auditlab-{role}]")
for args in VIEWS[view]:
    result = nodes.ssh(role, *args, check=False)
    text = (result.stdout + result.stderr).decode("utf-8", "replace")
    for name, ip in ips.items():
        text = text.replace(ip, f"<{name}>")
    print("$ " + " ".join(args)[:150])
    for line in text.splitlines():
        print("  " + line[:150])
