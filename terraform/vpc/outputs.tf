output "node_addresses" {
  value       = { for role, vm in cloudstack_instance.node : role => vm.ip_address }
  description = "Private addresses inside the VPC tiers."
  sensitive   = true
}
output "public_addresses" {
  value       = { for tier, ip in cloudstack_ipaddress.tier : tier => ip.ip_address }
  description = "Port-forwarding addresses per tier. Do not submit this output."
  sensitive   = true
}
