output "node_addresses" {
  value       = { for role, vm in cloudstack_instance.node : role => vm.ip_address }
  description = "Private addresses for the operator. Do not submit this output."
  sensitive   = true
}
