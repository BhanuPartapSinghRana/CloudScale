output "host" {
  value = aws_db_instance.this.address
}
output "secret" {
  value = aws_secretsmanager_secret.app.arn
}
output "id" {
  value = aws_db_instance.this.identifier
}
output "multi_az" {
  value = aws_db_instance.this.multi_az
}
output "backup_days" {
  value = aws_db_instance.this.backup_retention_period
}
