data "aws_availability_zones" "regional" {
  state = "available"
  filter {
    name   = "zone-type"
    values = ["availability-zone"]
  }
}
locals {
  azs = slice(sort(data.aws_availability_zones.regional.names), 0, 2)
  subnets = merge([for tier, offset in { public = 0, app = 10, db = 20 } : {
    for i in range(2) : "${tier}${i}" => { tier = tier, index = i, number = offset + i }
  }]...)
  nat_count = var.ha ? 2 : 1
}
resource "aws_vpc" "this" {
  cidr_block           = var.cidr
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags                 = { Name = var.name }
}
resource "aws_subnet" "this" {
  for_each                = local.subnets
  vpc_id                  = aws_vpc.this.id
  availability_zone       = local.azs[each.value.index]
  cidr_block              = cidrsubnet(var.cidr, 8, each.value.number)
  map_public_ip_on_launch = false
  tags                    = { Name = "${var.name}-${each.key}", Tier = each.value.tier }
}
resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = var.name }
}
resource "aws_eip" "nat" {
  count  = local.nat_count
  domain = "vpc"
  tags   = { Name = "${var.name}-nat${count.index}" }
}
resource "aws_nat_gateway" "this" {
  count         = local.nat_count
  allocation_id = aws_eip.nat[count.index].id
  subnet_id     = aws_subnet.this["public${count.index}"].id
  depends_on    = [aws_internet_gateway.this]
  tags          = { Name = "${var.name}-${count.index}" }
}
resource "aws_route_table" "this" {
  for_each = toset(["public", "app0", "app1", "db"])
  vpc_id   = aws_vpc.this.id
  tags     = { Name = "${var.name}-${each.key}" }
}
resource "aws_route_table_association" "this" {
  for_each       = local.subnets
  subnet_id      = aws_subnet.this[each.key].id
  route_table_id = aws_route_table.this[each.value.tier == "app" ? each.key : each.value.tier].id
}
resource "aws_route" "internet" {
  route_table_id         = aws_route_table.this["public"].id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.this.id
}
resource "aws_route" "egress" {
  count                  = 2
  route_table_id         = aws_route_table.this["app${count.index}"].id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.this[count.index % local.nat_count].id
}
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.this.id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [for i in range(2) : aws_route_table.this["app${i}"].id]
  tags              = { Name = var.name }
}

resource "aws_security_group" "tier" {
  for_each    = toset(["alb", "app", "db", "setup"])
  name_prefix = "${var.name}-${each.key}-"
  description = "CloudScale ${each.key}"
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${var.name}-${each.key}" }
  lifecycle {
    create_before_destroy = true
  }
}
resource "aws_vpc_security_group_ingress_rule" "client" {
  for_each          = var.https ? toset(["80", "443"]) : toset(["80"])
  security_group_id = aws_security_group.tier["alb"].id
  ip_protocol       = "tcp"
  from_port         = tonumber(each.key)
  to_port           = tonumber(each.key)
  cidr_ipv4         = var.client_cidr
}
locals {
  links = {
    web    = { from = "alb", to = "app", port = 8080 }
    data   = { from = "app", to = "db", port = 5432 }
    schema = { from = "setup", to = "db", port = 5432 }
  }
}
resource "aws_vpc_security_group_ingress_rule" "tier" {
  for_each                     = local.links
  security_group_id            = aws_security_group.tier[each.value.to].id
  referenced_security_group_id = aws_security_group.tier[each.value.from].id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
}
resource "aws_vpc_security_group_egress_rule" "tier" {
  for_each                     = local.links
  security_group_id            = aws_security_group.tier[each.value.from].id
  referenced_security_group_id = aws_security_group.tier[each.value.to].id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
}
resource "aws_vpc_security_group_egress_rule" "https" {
  for_each          = toset(["app", "setup"])
  security_group_id = aws_security_group.tier[each.key].id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}
