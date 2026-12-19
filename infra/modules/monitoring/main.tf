data "aws_caller_identity" "current" {}
resource "aws_sns_topic" "operations" {
  name = "${var.name}-alerts"
}
resource "aws_sns_topic_policy" "this" {
  arn = aws_sns_topic.operations.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "CloudWatch"
        Effect    = "Allow", Action = "sns:Publish"
        Principal = { Service = "cloudwatch.amazonaws.com" }
        Resource  = aws_sns_topic.operations.arn
        Condition = {
          ArnLike      = { "aws:SourceArn" = "arn:aws:cloudwatch:${var.region}:${data.aws_caller_identity.current.account_id}:alarm:${var.name}-*" }
          StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
        }
      }
    ]
  })
}
resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.operations.arn
  protocol  = "email"
  endpoint  = var.email
}

locals {
  lb    = { LoadBalancer = var.fleet.alb }
  group = merge(local.lb, { TargetGroup = var.fleet.target })
  alarms = {
    cpu = {
      namespace  = "AWS/EC2", metric = "CPUUtilization", stat = "Average"
      dimensions = { AutoScalingGroupName = var.fleet.asg }
      threshold  = 80, period = 300, low = false, missing = "notBreaching"
    }
    targets = {
      namespace  = "AWS/ApplicationELB", metric = "HealthyHostCount", stat = "Maximum"
      dimensions = local.group
      threshold  = var.fleet.minimum, period = 60, low = true, missing = "breaching"
    }
    ready = {
      namespace  = "CloudScale/${var.environment}", metric = "Ready", stat = "Minimum"
      dimensions = {}
      threshold  = 1, period = 120, low = true, missing = "breaching"
    }
    storage = {
      namespace  = "AWS/RDS", metric = "FreeStorageSpace", stat = "Minimum"
      dimensions = { DBInstanceIdentifier = var.db_id }
      threshold  = 5368709120, period = 300, low = true, missing = "notBreaching"
    }
  }
  traffic = {
    requests = "RequestCount"
    upstream = "HTTPCode_Target_5XX_Count"
    edge     = "HTTPCode_ELB_5XX_Count"
  }
  rate  = "IF((requests+edge)>0,100*(upstream+edge)/(requests+edge),0)"
  topic = [aws_sns_topic.operations.arn]
}

resource "aws_cloudwatch_metric_alarm" "ops" {
  for_each            = local.alarms
  alarm_name          = "${var.name}-${each.key}"
  alarm_description   = "Investigate ${each.value.metric} on ${var.name}. See docs/OPERATIONS.md."
  comparison_operator = each.value.low ? "LessThanThreshold" : "GreaterThanThreshold"
  threshold           = each.value.threshold
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  period              = each.value.period
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dimensions
  statistic           = each.value.stat
  treat_missing_data  = each.value.missing
  alarm_actions       = local.topic
  ok_actions          = local.topic
}

resource "aws_cloudwatch_metric_alarm" "errors" {
  alarm_name          = "${var.name}-5xx"
  alarm_description   = "Combined ALB and target 5xx rate exceeds 2 percent"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 2
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.topic
  ok_actions          = local.topic
  dynamic "metric_query" {
    for_each = local.traffic
    content {
      id          = metric_query.key
      return_data = false
      metric {
        metric_name = metric_query.value
        namespace   = "AWS/ApplicationELB"
        dimensions  = local.lb
        period      = 60
        stat        = "Sum"
      }
    }
  }
  metric_query {
    id          = "rate"
    expression  = local.rate
    label       = "HTTP 5xx percent"
    return_data = true
  }
}

resource "aws_cloudwatch_dashboard" "this" {
  dashboard_name = var.name
  dashboard_body = jsonencode({ widgets = [
    for i, panel in [
      { title = "Requests / min", stat = "Sum", metrics = [["AWS/ApplicationELB", "RequestCount", "LoadBalancer", var.fleet.alb]] },
      { title = "5xx (%)", stat = "Sum", metrics = concat(
        [[{ expression = local.rate, label = "5xx %", id = "rate" }]],
        [for id, metric in local.traffic : ["AWS/ApplicationELB", metric, "LoadBalancer", var.fleet.alb, { id = id, visible = false }]]
      ) },
      { title = "Healthy targets", stat = "Maximum", metrics = [["AWS/ApplicationELB", "HealthyHostCount", "LoadBalancer", var.fleet.alb, "TargetGroup", var.fleet.target]] },
      { title = "Readiness (1 = healthy)", stat = "Minimum", metrics = [["CloudScale/${var.environment}", "Ready"]] },
      { title = "CPU (%)", stat = "Average", metrics = [
        ["AWS/EC2", "CPUUtilization", "AutoScalingGroupName", var.fleet.asg],
        ["AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", var.db_id]
      ] },
      { title = "Fleet size", stat = "Average", metrics = [
        ["AWS/AutoScaling", "GroupDesiredCapacity", "AutoScalingGroupName", var.fleet.asg],
        ["AWS/AutoScaling", "GroupInServiceInstances", "AutoScalingGroupName", var.fleet.asg]
      ] }
      ] : {
      type       = "metric", width = 12, height = 6, x = (i % 2) * 12, y = floor(i / 2) * 6
      properties = merge(panel, { region = var.region, view = "timeSeries", period = i == 4 ? 300 : 60 })
    }
  ] })
}

resource "aws_budgets_budget" "monthly" {
  name         = "${var.name}-account-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.budget)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  dynamic "notification" {
    for_each = [80, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold_type             = "PERCENTAGE"
      threshold                  = notification.value
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.email]
    }
  }
}
