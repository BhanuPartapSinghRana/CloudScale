output "vpc_id" {
  value = aws_vpc.this.id
}
output "groups" {
  value = { for key, sg in aws_security_group.tier : key => sg.id }
}
output "public" {
  value = [for i in range(2) : aws_subnet.this["public${i}"].id]
}
output "app" {
  value = [for i in range(2) : aws_subnet.this["app${i}"].id]
}
output "db" {
  value = [for i in range(2) : aws_subnet.this["db${i}"].id]
}
output "azs" {
  value = local.azs
}
output "nat_count" {
  value = length(aws_nat_gateway.this)
}
