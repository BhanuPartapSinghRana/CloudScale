locals {
  tls      = var.certificate_arn != null
  sha      = filesha256(var.release)
  hostname = var.domain == null ? aws_lb.this.dns_name : var.domain
}
resource "aws_lb" "this" {
  name                       = var.name
  load_balancer_type         = "application"
  internal                   = false
  subnets                    = var.network.public
  security_groups            = [var.network.groups.alb]
  drop_invalid_header_fields = true
  enable_deletion_protection = var.protect
}
resource "aws_lb_target_group" "app" {
  name                 = var.name
  vpc_id               = var.network.vpc_id
  target_type          = "instance"
  port                 = 8080
  protocol             = "HTTP"
  deregistration_delay = 30
  health_check {
    path                = "/healthz"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
    matcher             = "200"
  }
}
resource "aws_lb_listener" "web" {
  load_balancer_arn = aws_lb.this.arn
  port              = local.tls ? 443 : 80
  protocol          = local.tls ? "HTTPS" : "HTTP"
  certificate_arn   = var.certificate_arn
  ssl_policy        = local.tls ? "ELBSecurityPolicy-TLS13-1-2-Res-2021-06" : null
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.app.arn
  }
}
resource "aws_lb_listener" "redirect" {
  count             = local.tls ? 1 : 0
  load_balancer_arn = aws_lb.this.arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type = "redirect"
    redirect {
      host        = var.domain
      port        = "443"
      protocol    = "HTTPS"
      status_code = "HTTP_301"
    }
  }
}
resource "aws_route53_record" "alias" {
  count   = var.zone_id == null ? 0 : 1
  zone_id = var.zone_id
  name    = var.domain
  type    = "A"
  alias {
    name                   = aws_lb.this.dns_name
    zone_id                = aws_lb.this.zone_id
    evaluate_target_health = true
  }
}

resource "aws_s3_bucket" "release" {
  bucket_prefix = "${var.name}-code-"
  force_destroy = !var.protect
}
resource "aws_s3_bucket_public_access_block" "this" {
  bucket                  = aws_s3_bucket.release.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  bucket = aws_s3_bucket.release.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}
resource "aws_s3_bucket_policy" "tls" {
  bucket = aws_s3_bucket.release.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Deny", Principal = "*", Action = "s3:*",
      Resource  = [aws_s3_bucket.release.arn, "${aws_s3_bucket.release.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.this]
}
resource "aws_s3_object" "app" {
  bucket                 = aws_s3_bucket.release.id
  key                    = "releases/${local.sha}.zip"
  source                 = var.release
  source_hash            = local.sha
  server_side_encryption = "AES256"
  lifecycle {
    create_before_destroy = true
  }
}
resource "aws_iam_role" "app" {
  name_prefix = "${var.name}-web-"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ec2.amazonaws.com" } }]
  })
}
resource "aws_iam_role_policy" "app" {
  role = aws_iam_role.app.name
  name = "serve"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow", Action = "s3:GetObject"
        Resource = "${aws_s3_bucket.release.arn}/releases/*"
      },
      {
        Effect   = "Allow", Action = "secretsmanager:GetSecretValue"
        Resource = var.app_secret
      },
      {
        Effect    = "Allow", Action = "cloudwatch:PutMetricData", Resource = "*"
        Condition = { StringEquals = { "cloudwatch:namespace" = "CloudScale/${var.environment}" } }
      }
    ]
  })
}
resource "aws_iam_instance_profile" "app" {
  role        = aws_iam_role.app.name
  name_prefix = "${var.name}-"
}
data "aws_ssm_parameter" "al2023" {
  count = var.ami_id == null ? 1 : 0
  name  = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}
resource "aws_launch_template" "web" {
  name_prefix            = "${var.name}-"
  image_id               = var.ami_id != null ? var.ami_id : nonsensitive(data.aws_ssm_parameter.al2023[0].value)
  instance_type          = var.prod ? "t3.small" : "t3.micro"
  vpc_security_group_ids = [var.network.groups.app]
  user_data = base64encode(templatefile("${path.module}/init.sh.tftpl", {
    region = var.region, env = var.environment, db = var.db_host,
    secret = var.app_secret, digest = local.sha,
    url    = "s3://${aws_s3_bucket.release.id}/${aws_s3_object.app.key}"
  }))
  iam_instance_profile {
    arn = aws_iam_instance_profile.app.arn
  }
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  monitoring {
    enabled = var.prod
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_type           = "gp3"
      volume_size           = 10
      encrypted             = true
      delete_on_termination = true
    }
  }
  lifecycle {
    create_before_destroy = true
  }
}
resource "aws_autoscaling_group" "app" {
  name                      = var.name
  vpc_zone_identifier       = var.network.app
  min_size                  = var.minimum
  max_size                  = var.maximum
  desired_capacity          = var.minimum
  health_check_type         = "ELB"
  health_check_grace_period = 300
  default_instance_warmup   = 180
  target_group_arns         = [aws_lb_target_group.app.arn]
  wait_for_capacity_timeout = "15m"
  min_elb_capacity          = var.minimum
  enabled_metrics           = ["GroupDesiredCapacity", "GroupInServiceInstances"]
  launch_template {
    id      = aws_launch_template.web.id
    version = tostring(aws_launch_template.web.latest_version)
  }
  instance_refresh {
    strategy = "Rolling"
    preferences {
      min_healthy_percentage = 100
      max_healthy_percentage = 200
      instance_warmup        = 180
    }
  }
  dynamic "tag" {
    for_each = { Name = var.name, Project = "CloudScale", Environment = var.environment }
    content {
      key                 = tag.key
      value               = tag.value
      propagate_at_launch = true
    }
  }
  lifecycle {
    ignore_changes = [desired_capacity]
  }
  depends_on = [aws_lb_listener.web, aws_iam_role_policy.app]
}
resource "aws_autoscaling_policy" "traffic" {
  name                   = "${var.name}-traffic"
  autoscaling_group_name = aws_autoscaling_group.app.name
  policy_type            = "TargetTrackingScaling"
  target_tracking_configuration {
    target_value = var.target_requests
    predefined_metric_specification {
      predefined_metric_type = "ALBRequestCountPerTarget"
      resource_label         = "${aws_lb.this.arn_suffix}/${aws_lb_target_group.app.arn_suffix}"
    }
  }
}
resource "aws_autoscaling_policy" "cpu" {
  name                   = "${var.name}-cpu"
  autoscaling_group_name = aws_autoscaling_group.app.name
  policy_type            = "TargetTrackingScaling"
  target_tracking_configuration {
    target_value = 55
    predefined_metric_specification {
      predefined_metric_type = "ASGAverageCPUUtilization"
    }
  }
}
