output "loadgen_address" {
  description = "Private address for the operator. Do not submit this output."
  value       = cloudstack_instance.loadgen.ip_address
  sensitive   = true
}
