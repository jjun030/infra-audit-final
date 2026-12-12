variable "api_key" {
  description = "CloudStack API key from an untracked var file"
  type        = string
  sensitive   = true
}

variable "secret_key" {
  description = "CloudStack secret key from an untracked var file"
  type        = string
  sensitive   = true
}

variable "shared_network_id" {
  description = "Existing course Shared Network UUID"
  type        = string
}

variable "admin_cidr" {
  description = "VPN NAT egress address of the operator, IPv4 /32"
  type        = string
}

variable "ssh_public_key" {
  description = "Dedicated Ed25519 public key"
  type        = string
}

variable "prefix" {
  description = "Name prefix"
  type        = string
  default     = "auditlab"
}

variable "loadgen_offering" {
  description = "Larger than the VMs under test, so that the generator is not the bottleneck"
  type        = string
  default     = "Large"
}
