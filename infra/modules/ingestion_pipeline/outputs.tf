output "function_name" {
  description = "Ingestion Lambda function name."
  value       = aws_lambda_function.ingestion.function_name
}

output "function_arn" {
  description = "Ingestion Lambda function ARN."
  value       = aws_lambda_function.ingestion.arn
}

output "dlq_arn" {
  description = "Ingestion SQS Dead-Letter Queue ARN."
  value       = aws_sqs_queue.dlq.arn
}

output "dlq_url" {
  description = "Ingestion SQS Dead-Letter Queue URL."
  value       = aws_sqs_queue.dlq.url
}

output "schedule_arn" {
  description = "EventBridge Scheduler schedule ARN."
  value       = aws_scheduler_schedule.daily.arn
}

output "alerts_topic_arn" {
  description = "SNS alerts topic ARN."
  value       = aws_sns_topic.alerts.arn
}
