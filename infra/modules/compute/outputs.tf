output "url" {
  value = "${local.tls ? "https" : "http"}://${local.hostname}"
}
output "alb" {
  value = aws_lb.this.arn_suffix
}
output "target" {
  value = aws_lb_target_group.app.arn_suffix
}
output "target_arn" {
  value = aws_lb_target_group.app.arn
}
output "asg" {
  value = aws_autoscaling_group.app.name
}
output "alb_dns" {
  value = aws_lb.this.dns_name
}
output "minimum" {
  value = aws_autoscaling_group.app.min_size
}
output "maximum" {
  value = aws_autoscaling_group.app.max_size
}
