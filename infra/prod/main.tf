provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = { Project = "CloudScale", Environment = local.environment, ManagedBy = "Terraform" }
  }
}

locals {
  environment = "prod"
  prod        = true
  name        = "cloudscale-${local.environment}"
  release     = "${path.root}/../../.build/release.zip"
  protect     = !var.allow_teardown
}

module "network" {
  source      = "../modules/network"
  name        = local.name
  region      = var.region
  cidr        = "10.44.0.0/16"
  ha          = local.prod
  client_cidr = var.client_cidr
  https       = var.certificate_arn != null
}
module "database" {
  source     = "../modules/database"
  name       = local.name
  network    = module.network
  prod       = local.prod
  protect    = local.protect
  release    = local.release
  depends_on = [module.network]
}
module "compute" {
  source          = "../modules/compute"
  name            = local.name
  environment     = local.environment
  region          = var.region
  prod            = local.prod
  protect         = local.protect
  network         = module.network
  db_host         = module.database.host
  app_secret      = module.database.secret
  release         = local.release
  certificate_arn = var.certificate_arn
  domain          = var.domain
  zone_id         = var.zone_id
  ami_id          = var.ami_id
  minimum         = var.min_instances
  maximum         = 6
  target_requests = 600
  depends_on      = [module.database]
}
module "monitoring" {
  source      = "../modules/monitoring"
  name        = local.name
  environment = local.environment
  region      = var.region
  budget      = var.monthly_budget
  email       = var.alert_email
  fleet       = module.compute
  db_id       = module.database.id
}
