data "cloudstack_zone" "course" {
  filter {
    name  = "name"
    value = "^DKU$"
  }
}
data "cloudstack_template" "ubuntu" {
  template_filter = "featured"
  filter {
    name  = "name"
    value = "^Ubuntu_24[.]04$"
  }
}
data "cloudstack_service_offering" "small" {
  filter {
    name  = "name"
    value = "^Small$"
  }
}
data "cloudstack_service_offering" "store" {
  filter {
    name  = "name"
    value = "^${var.store_offering}$"
  }
}
locals {
  roles = toset(concat(["store"], [for n in range(var.collector_count) : "collector-${n + 1}"]))
  bootstrap = {
    ssh_pwauth          = false
    disable_root        = true
    ssh_authorized_keys = [var.ssh_public_key]
    packages            = ["ufw", "openssl", "python3"]
    runcmd = [
      ["ufw", "default", "deny", "incoming"],
      ["ufw", "allow", "from", var.admin_cidr, "to", "any", "port", "22", "proto", "tcp"],
      ["ufw", "--force", "enable"]
    ]
  }
}
resource "cloudstack_instance" "node" {
  for_each         = local.roles
  name             = "${var.prefix}-${each.key}"
  display_name     = "${var.prefix}-${each.key}"
  service_offering = each.key == "store" ? data.cloudstack_service_offering.store.id : data.cloudstack_service_offering.small.id
  network_id       = var.shared_network_id
  template         = data.cloudstack_template.ubuntu.id
  zone             = data.cloudstack_zone.course.name
  root_disk_size   = 20
  expunge          = true # destroy 시 휴지통에 남기지 않아야 같은 이름으로 재생성되고 쿼터가 반환된다
  user_data        = "#cloud-config\n${yamlencode(local.bootstrap)}"
}

