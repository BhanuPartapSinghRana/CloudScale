mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
}
variables {
  account_id  = "123456789012"
  alert_email = "test@example.com"
  client_cidr = "192.0.2.1/32"

}
run "topology" {
  command = plan
  assert {
    condition     = length(module.network.public) == 2 && length(module.network.app) == 2 && length(module.network.db) == 2 && module.network.nat_count == 1
    error_message = "Invalid subnet or NAT layout."
  }
  assert {
    condition     = module.database.multi_az == false && module.database.backup_days == 1
    error_message = "Database redundancy or retention changed."
  }
  assert {
    condition     = module.compute.minimum == 1 && module.compute.maximum == 3 && module.monitoring.dashboard == "cloudscale-dev"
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
    min_instances = 0
  }
  expect_failures = [var.min_instances]
}
