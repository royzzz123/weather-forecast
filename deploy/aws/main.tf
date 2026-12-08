# Scheduled ingestion on AWS: S3 lake + ECR image + Fargate task per job,
# triggered by EventBridge Scheduler at the same UTC times as deploy/crontab.txt.
#
#   terraform init && terraform apply -var account_id=970061059570
#   then build/push the image (see deploy/aws/README.md)

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = ">= 5.60" }
  }
}

variable "account_id" { type = string }
variable "region" {
  type    = string
  default = "ap-south-1" # Mumbai
}
variable "image_tag" {
  type    = string
  default = "latest"
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]
}

locals {
  name = "wxp"
  jobs = {
    forecast_00z  = "cron(0 8,10,13 * * ? *)"
    forecast_12z  = "cron(0 20,22 * * ? *)"
    iex_dam       = "cron(45 8,10 * * ? *)"
    psp_daily     = "cron(30 6,9 * * ? *)"
    era5_daily    = "cron(0 3 * * ? *)"
    era5_finalize = "cron(0 4 2 * ? *)"
  }
}

# ---------------------------------------------------------------- storage
resource "aws_s3_bucket" "lake" {
  bucket = "${local.name}-lake-${var.account_id}"
}

resource "aws_s3_bucket_versioning" "lake" {
  bucket = aws_s3_bucket.lake.id
  versioning_configuration { status = "Enabled" } # bronze is immutable; versioning protects silver/gold syncs
}

resource "aws_s3_bucket_public_access_block" "lake" {
  bucket                  = aws_s3_bucket.lake.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_ecr_repository" "wxp" {
  name                 = local.name
  image_tag_mutability = "MUTABLE"
}

# ---------------------------------------------------------------- compute
resource "aws_cloudwatch_log_group" "wxp" {
  name              = "/ecs/${local.name}"
  retention_in_days = 30
}

resource "aws_ecs_cluster" "wxp" {
  name = local.name
}

data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "exec" {
  name               = "${local.name}-exec"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "exec" {
  role       = aws_iam_role.exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role" "task" {
  name               = "${local.name}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "task_s3" {
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:ListBucket"], Resource = aws_s3_bucket.lake.arn },
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], Resource = "${aws_s3_bucket.lake.arn}/*" },
    ]
  })
}

resource "aws_ecs_task_definition" "wxp" {
  family                   = local.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 4096
  execution_role_arn       = aws_iam_role.exec.arn
  task_role_arn            = aws_iam_role.task.arn
  ephemeral_storage { size_in_gib = 30 }
  container_definitions = jsonencode([{
    name        = local.name
    image       = "${aws_ecr_repository.wxp.repository_url}:${var.image_tag}"
    essential   = true
    environment = [{ name = "WXP_BUCKET", value = aws_s3_bucket.lake.bucket }, { name = "WXP_DATA", value = "/data" }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.wxp.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "job"
      }
    }
  }])
}

# Default VPC public subnets keep this small (task needs outbound internet only).
data "aws_vpc" "default" { default = true }
data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}
resource "aws_security_group" "egress" {
  name   = "${local.name}-egress"
  vpc_id = data.aws_vpc.default.id
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ---------------------------------------------------------------- schedules
data "aws_iam_policy_document" "sched_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${local.name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.sched_assume.json
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecs:RunTask"], Resource = "${aws_ecs_task_definition.wxp.arn_without_revision}:*" },
      { Effect = "Allow", Action = ["iam:PassRole"], Resource = [aws_iam_role.exec.arn, aws_iam_role.task.arn] },
    ]
  })
}

resource "aws_scheduler_schedule" "job" {
  for_each                     = local.jobs
  name                         = "${local.name}-${replace(each.key, "_", "-")}"
  schedule_expression          = each.value
  schedule_expression_timezone = "UTC"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_ecs_cluster.wxp.arn
    role_arn = aws_iam_role.scheduler.arn
    ecs_parameters {
      task_definition_arn = aws_ecs_task_definition.wxp.arn_without_revision
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = data.aws_subnets.default.ids
        security_groups  = [aws_security_group.egress.id]
        assign_public_ip = true
      }
    }
    input = jsonencode({ containerOverrides = [{ name = local.name, command = ["job", each.key] }] })
    retry_policy {
      maximum_retry_attempts       = 2
      maximum_event_age_in_seconds = 3600
    }
  }
}

output "bucket" { value = aws_s3_bucket.lake.bucket }
output "ecr" { value = aws_ecr_repository.wxp.repository_url }
