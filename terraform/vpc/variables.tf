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
variable "admin_cidr" {
  description = "Source address the guests see for the operator (the VPN NAT egress), IPv4 /32"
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
  description = "Name prefix of every resource in this stack"
  type        = string
  default     = "auditlab-vpc"
  validation {
    condition     = can(regex("^auditlab-[a-z0-9-]{1,12}$", var.prefix))
    error_message = "Keep the auditlab- prefix."
  }
}
