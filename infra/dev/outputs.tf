output "url" {
  value = module.compute.url
}
output "deployment" {
  value = {
    region      = var.region
    account     = var.account_id
    environment = local.environment
    url         = module.compute.url
    alb_dns     = module.compute.alb_dns
    asg         = module.compute.asg
    target_arn  = module.compute.target_arn
    min         = module.compute.minimum
    max         = module.compute.maximum
    zones       = module.network.azs
    db          = module.database.id
    dashboard   = module.monitoring.dashboard
    topic       = module.monitoring.topic
    release     = filesha256(local.release)
  }
}
