source: zip-for-walkthrough.zip
new folder has .work or .terraform: False
terraform and tflint come from PATH; no provider cache or plugin directory is configured
[ok] README 1: missing inputs are named -> exit 1 (expected 1, must show: missing)
    missing C:\Users\[USER]\AppData\Local\Temp\auditlab 새 폴더 jczm56ex\DKU-InfraAudit\secret.tfvars: create it with two lines, api_key = "..." and secret_key = "..." (CloudStack console > account > API keys). It must stay outside the repository.
inputs: the operator's secret.tfvars and vpc.tfvars, copied into the temporary work folder
[ok] README 1: inputs present, tools found on PATH -> exit 0 (expected 0, must show: terraform:)
    vpc.tfvars: {'admin_cidr': 'set', 'ssh_public_key': 'set', 'prefix': 'set'}
    openssl: C:\Program Files\Git\ucrt64\bin\openssl.EXE
    terraform: C:\Users\[USER]\Desktop\대학교\3학년 2학기\인프라설계및구축\infra-audit\.work\terraform\terraform.EXE
    tflint: C:\Users\[USER]\Desktop\대학교\3학년 2학기\인프라설계및구축\infra-audit\.work\tflint\tflint.EXE
[ok] README 2: terraform -chdir=terraform/vpc init -> exit 0 (expected 0, must show: Terraform has been successfully initialized)
    - Installing cloudstack/cloudstack v0.5.0...
    - Installed cloudstack/cloudstack v0.5.0 (self-signed, key ID 484248210EE3D884)
    should now work.
    If you ever set or change modules or backend configuration for Terraform,
    rerun this command to reinitialize your working directory. If you forget, other
    commands will detect it and remind you to do so if necessary.
[ok] README 2: terraform -chdir=terraform/vpc fmt -check -> exit 0 (expected 0)
[ok] README 2: terraform -chdir=terraform/vpc validate -> exit 0 (expected 0, must show: Success!)
    Success! The configuration is valid.
[ok] README 2: tflint --chdir=terraform/vpc -> exit 0 (expected 0)
[ok] README 2: python -I tf_vpc.py plan (plan + 4 policies) -> exit 0 (expected 0, must show: policy_fixture_open_ingress_refused=1)
    Plan: 16 to add, 0 to change, 0 to destroy.
    EVIDENCE policy_scope=1
    EVIDENCE policy_size=1
    EVIDENCE policy_ingress=1
    EVIDENCE policy_forwards=1
    EVIDENCE policy_fixture_open_ingress_refused=1
    names: auditlab-vpc, auditlab-vpc-app, auditlab-vpc-app-acl, auditlab-vpc-backup, auditlab-vpc-collector-1, auditlab-vpc-collector-2, auditlab-vpc-data, auditlab-vpc-data-acl, auditlab-vpc-replica, auditlab-vpc-store
    plan sha256 29d73c4b6cb12f7045468e16812842701a84f4a05211940c6ecb3ebcb92173bd | NOT APPLIED
[ok] README 3-A: deploy_vpc.py --prepare-only (new CA and tokens) -> exit 0 (expected 0, must show: new tokens)
    new private CA in C:\Users\[USER]\AppData\Local\Temp\auditlab 새 폴더 jczm56ex\DKU-InfraAudit\work\pki-vpc
    new tokens in C:\Users\[USER]\AppData\Local\Temp\auditlab 새 폴더 jczm56ex\DKU-InfraAudit\work\pki-vpc\tokens.json (values not shown)
[ok] README 3-A: deploy_vpc.py --rehearsal (write/read on loopback) -> exit 0 (expected 0, must show: 'replica_has_event': True)
    loopback rehearsal {'post_201': True, 'repeat_200': True, 'read_200': True, 'read_token_cannot_write': True, 'replica_has_event': True}
failed steps: none; nothing was applied
