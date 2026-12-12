variable "api_key" {
  description = "CloudStack API key. Pass it through an untracked var file or TF_VAR_api_key"
  type        = string
  sensitive   = true
}
variable "secret_key" {
  description = "CloudStack secret key. Pass it through an untracked var file or TF_VAR_secret_key"
  type        = string
  sensitive   = true
}
variable "shared_network_id" {
  description = "Existing course Shared Network UUID"
  type        = string
}
variable "admin_cidr" {
  description = "Source address the guests see for the operator (the VPN NAT egress, not the 10.8.x.x client address), IPv4 /32"
  type        = string
  validation {
    condition     = can(cidrnetmask(var.admin_cidr)) && endswith(var.admin_cidr, "/32")
    error_message = "Supply the single VPN operator address with /32."
  }
}
variable "ssh_public_key" {
  description = "Dedicated Ed25519 public key for the ubuntu account"
  type        = string
  validation {
    condition     = can(regex("^ssh-ed25519 [A-Za-z0-9+/=]+( [^\r\n]*)?$", var.ssh_public_key))
    error_message = "Use a single OpenSSH Ed25519 public key line."
  }
}
variable "prefix" {
  description = "Name prefix of every VM in this stack"
  type        = string
  default     = "auditlab"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.prefix))
    error_message = "Use a short lowercase DNS name prefix."
  }
}
variable "collector_count" {
  description = "Number of collectors: 1 for the baseline, 2 for failover"
  type        = number
  default     = 2
  validation {
    condition     = contains([1, 2], var.collector_count)
    error_message = "Select one collector for the baseline or two for failover."
  }
}
variable "store_offering" {
  description = "Service offering of the store only, which is the bottleneck tier"
  type        = string
  default     = "Small"
  validation {
    condition     = contains(["Small", "Medium"], var.store_offering)
    error_message = "Select Small or Medium."
  }
}
