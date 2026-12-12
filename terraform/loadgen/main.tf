# A temporary load generator inside the school network, in its own state so that
# creating or destroying it can never touch the service VMs.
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

data "cloudstack_service_offering" "loadgen" {
  filter {
    name  = "name"
    value = "^${var.loadgen_offering}$"
  }
}

resource "cloudstack_instance" "loadgen" {
  name             = "${var.prefix}-loadgen"
  display_name     = "${var.prefix}-loadgen"
  service_offering = data.cloudstack_service_offering.loadgen.id
  network_id       = var.shared_network_id
  template         = data.cloudstack_template.ubuntu.id
  zone             = data.cloudstack_zone.course.name
  root_disk_size   = 20
  expunge          = true
  user_data = "#cloud-config\n${yamlencode({
    ssh_pwauth          = false
    disable_root        = true
    ssh_authorized_keys = [var.ssh_public_key]
    packages            = ["ufw", "python3"]
    runcmd = [
      ["ufw", "default", "deny", "incoming"],
      ["ufw", "allow", "from", var.admin_cidr, "to", "any", "port", "22", "proto", "tcp"],
      ["ufw", "--force", "enable"],
    ]
  })}"
}
