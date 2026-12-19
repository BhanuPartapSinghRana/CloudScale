resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.network.db
}

resource "aws_secretsmanager_secret" "app" {
  name_prefix             = "${var.name}-runtime-"
  recovery_window_in_days = var.prod ? 7 : 0
}

resource "aws_db_instance" "this" {
  identifier                  = var.name
  engine                      = "postgres"
  engine_version              = "17"
  auto_minor_version_upgrade  = true
  instance_class              = var.prod ? "db.t4g.small" : "db.t4g.micro"
  allocated_storage           = var.prod ? 50 : 20
  max_allocated_storage       = var.prod ? 200 : 40
  storage_type                = "gp3"
  storage_encrypted           = true
  db_name                     = "cloudscale"
  username                    = "cs_owner"
  manage_master_user_password = true
  port                        = 5432
  publicly_accessible         = false
  db_subnet_group_name        = aws_db_subnet_group.this.name
  vpc_security_group_ids      = [var.network.groups.db]
  multi_az                    = var.prod
  backup_retention_period     = var.prod ? 14 : 1
  backup_window               = "02:00-03:00"
  maintenance_window          = "sun:04:00-sun:05:00"
  copy_tags_to_snapshot       = true
  deletion_protection         = var.protect
  skip_final_snapshot         = !var.prod
  final_snapshot_identifier   = var.prod ? "${aws_secretsmanager_secret.app.name}-final" : null
  apply_immediately           = !var.prod
}

locals {
  function_name = "${var.name}-schema"
  master        = aws_db_instance.this.master_user_secret[0].secret_arn
}
resource "aws_cloudwatch_log_group" "schema" {
  name              = "/aws/lambda/${local.function_name}"
  retention_in_days = var.prod ? 30 : 7
}
resource "aws_iam_role" "setup" {
  name_prefix = "${local.function_name}-"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}
resource "aws_iam_role_policy" "setup" {
  role = aws_iam_role.setup.name
  name = "initialize"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow", Action = ["secretsmanager:GetSecretValue"]
        Resource = [local.master, aws_secretsmanager_secret.app.arn]
      },
      {
        Effect   = "Allow", Action = ["secretsmanager:PutSecretValue", "secretsmanager:DescribeSecret"]
        Resource = aws_secretsmanager_secret.app.arn
      },
      {
        Effect   = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.schema.arn}:*"
      },
      {
        Effect = "Allow"
        Action = ["ec2:CreateNetworkInterface", "ec2:DescribeNetworkInterfaces", "ec2:DescribeSubnets",
        "ec2:DeleteNetworkInterface", "ec2:AssignPrivateIpAddresses", "ec2:UnassignPrivateIpAddresses"]
        Resource = "*"
      },
      {
        Effect    = "Deny", Action = "ec2:*", Resource = "*"
        Condition = { Null = { "lambda:SourceFunctionArn" = "false" } }
      }
    ]
  })
}
resource "aws_lambda_function" "setup" {
  function_name    = local.function_name
  role             = aws_iam_role.setup.arn
  runtime          = "python3.12"
  handler          = "migrate.handler"
  timeout          = 90
  memory_size      = 256
  filename         = var.release
  source_code_hash = filebase64sha256(var.release)
  vpc_config {
    subnet_ids         = var.network.app
    security_group_ids = [var.network.groups.setup]
  }
  environment {
    variables = {
      DB_HOST       = aws_db_instance.this.address
      MASTER_SECRET = local.master
      APP_SECRET    = aws_secretsmanager_secret.app.arn
    }
  }
  depends_on = [aws_iam_role_policy.setup]
}
resource "aws_lambda_invocation" "schema" {
  function_name = aws_lambda_function.setup.function_name
  input = jsonencode({
    digest   = aws_lambda_function.setup.source_code_hash
    database = aws_db_instance.this.resource_id
    secret   = aws_secretsmanager_secret.app.arn
  })
  lifecycle {
    postcondition {
      condition     = try(jsondecode(self.result).schema, 0) == 1
      error_message = "Database initialization failed. Check the schema Lambda log group."
    }
  }
}
