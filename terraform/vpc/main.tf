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

locals {
  vpc_cidr = "172.30.0.0/16"
  tiers = {
    app  = { cidr = "172.30.1.0/24", gateway = "172.30.1.1" }
    data = { cidr = "172.30.2.0/24", gateway = "172.30.2.1" }
  }
  # role => tier, fixed address, SSH port on the tier's public address
  nodes = {
    "collector-1" = { tier = "app", ip = "172.30.1.11", ssh = 2201 }
    "collector-2" = { tier = "app", ip = "172.30.1.12", ssh = 2202 }
    "store"       = { tier = "data", ip = "172.30.2.21", ssh = 2203 }
    "replica"     = { tier = "data", ip = "172.30.2.22", ssh = 2204 }
    "backup"      = { tier = "data", ip = "172.30.2.23", ssh = 2205 }
  }
  collector_ports = { "collector-1" = 8443, "collector-2" = 8444 }
  # Outbound only for packages, DNS and time. Replies to allowed inbound traffic need no rule.
  egress = [
    { protocol = "tcp", ports = ["80", "443"], cidr = "0.0.0.0/0" },
    { protocol = "udp", ports = ["53", "123"], cidr = "0.0.0.0/0" },
  ]
}

resource "cloudstack_vpc" "lab" {
  name         = var.prefix
  display_text = var.prefix
  cidr         = local.vpc_cidr
  vpc_offering = "Default VPC offering"
  zone         = data.cloudstack_zone.course.name
}

resource "cloudstack_network_acl" "tier" {
  for_each    = local.tiers
  name        = "${var.prefix}-${each.key}-acl"
  description = "${each.key} tier"
  vpc_id      = cloudstack_vpc.lab.id
}

resource "cloudstack_network_acl_rule" "app" {
  acl_id = cloudstack_network_acl.tier["app"].id
  rule {
    action       = "allow"
    cidr_list    = [var.admin_cidr]
    protocol     = "tcp"
    ports        = ["22", "8443"]
    traffic_type = "ingress"
  }
  dynamic "rule" {
    for_each = concat(local.egress, [{ protocol = "tcp", ports = ["9443"], cidr = local.tiers.data.cidr }])
    content {
      action       = "allow"
      cidr_list    = [rule.value.cidr]
      protocol     = rule.value.protocol
      ports        = rule.value.ports
      traffic_type = "egress"
    }
  }
}

resource "cloudstack_network_acl_rule" "data" {
  acl_id = cloudstack_network_acl.tier["data"].id
  rule {
    action       = "allow"
    cidr_list    = [var.admin_cidr]
    protocol     = "tcp"
    ports        = ["22"]
    traffic_type = "ingress"
  }
  rule {
    action       = "allow"
    cidr_list    = [local.tiers.app.cidr]
    protocol     = "tcp"
    ports        = ["9443"]
    traffic_type = "ingress"
  }
  dynamic "rule" {
    for_each = local.egress
    content {
      action       = "allow"
      cidr_list    = [rule.value.cidr]
      protocol     = rule.value.protocol
      ports        = rule.value.ports
      traffic_type = "egress"
    }
  }
}

resource "cloudstack_network" "tier" {
  for_each         = local.tiers
  name             = "${var.prefix}-${each.key}"
  display_text     = "${var.prefix}-${each.key}"
  cidr             = each.value.cidr
  gateway          = each.value.gateway
  network_offering = "DefaultIsolatedNetworkOfferingForVpcNetworksNoLB"
  vpc_id           = cloudstack_vpc.lab.id
  acl_id           = cloudstack_network_acl.tier[each.key].id
  zone             = data.cloudstack_zone.course.name
}

resource "cloudstack_instance" "node" {
  for_each         = local.nodes
  name             = "${var.prefix}-${each.key}"
  display_name     = "${var.prefix}-${each.key}"
  service_offering = data.cloudstack_service_offering.small.id
  network_id       = cloudstack_network.tier[each.value.tier].id
  ip_address       = each.value.ip
  template         = data.cloudstack_template.ubuntu.id
  zone             = data.cloudstack_zone.course.name
  root_disk_size   = 20
  expunge          = true
  user_data = "#cloud-config\n${yamlencode({
    ssh_pwauth          = false
    disable_root        = true
    ssh_authorized_keys = [var.ssh_public_key]
    packages            = ["ufw", "openssl", "python3"]
    runcmd = [
      ["ufw", "default", "deny", "incoming"],
      ["ufw", "allow", "from", var.admin_cidr, "to", "any", "port", "22", "proto", "tcp"],
      # Port forwarding may arrive with the router as source; the tier ACL already limits it to admin_cidr.
      ["ufw", "allow", "from", local.tiers[each.value.tier].gateway, "to", "any", "port", "22", "proto", "tcp"],
      ["ufw", "--force", "enable"]
    ]
  })}"
}

# One public address per tier: a VPC address serves the tier of its first forwarding rule only.
resource "cloudstack_ipaddress" "tier" {
  for_each = local.tiers
  vpc_id   = cloudstack_vpc.lab.id
  zone     = data.cloudstack_zone.course.name
}

resource "cloudstack_port_forward" "app" {
  ip_address_id = cloudstack_ipaddress.tier["app"].id
  dynamic "forward" {
    for_each = { for role, node in local.nodes : role => node if node.tier == "app" }
    content {
      protocol           = "tcp"
      private_port       = 22
      public_port        = forward.value.ssh
      virtual_machine_id = cloudstack_instance.node[forward.key].id
    }
  }
  dynamic "forward" {
    for_each = local.collector_ports
    content {
      protocol           = "tcp"
      private_port       = 8443
      public_port        = forward.value
      virtual_machine_id = cloudstack_instance.node[forward.key].id
    }
  }
}

resource "cloudstack_port_forward" "data" {
  ip_address_id = cloudstack_ipaddress.tier["data"].id
  dynamic "forward" {
    for_each = { for role, node in local.nodes : role => node if node.tier == "data" }
    content {
      protocol           = "tcp"
      private_port       = 22
      public_port        = forward.value.ssh
      virtual_machine_id = cloudstack_instance.node[forward.key].id
    }
  }
}
