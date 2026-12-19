mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
}
variables {
  account_id      = "123456789012"
  alert_email     = "test@example.com"
  client_cidr     = "192.0.2.1/32"
  domain          = "service.example.com"
  certificate_arn = "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000"
  zone_id         = "ZABC123456789"
}
run "topology" {
  command = plan
  assert {
    condition     = length(module.network.public) == 2 && length(module.network.app) == 2 && length(module.network.db) == 2 && module.network.nat_count == 2
    error_message = "Invalid subnet or NAT layout."
  }
  assert {
    condition     = module.database.multi_az == true && module.database.backup_days == 14
    error_message = "Database redundancy or retention changed."
  }
  assert {
    condition     = module.compute.minimum == 2 && module.compute.maximum == 6 && module.monitoring.dashboard == "cloudscale-prod"
    error_message = "Fleet or dashboard defaults changed."
  }
}
run "reject_open_access" {
  command = plan
  variables {
    client_cidr = "0.0.0.0/0"
  }
  expect_failures = [var.client_cidr]
}
run "reject_unsafe_capacity" {
  command = plan
  variables {
    min_instances = 1
  }
  expect_failures = [var.min_instances]
}
