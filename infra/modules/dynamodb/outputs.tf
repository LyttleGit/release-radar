output "table_name" {
  description = "DynamoDB table name."
  value       = aws_dynamodb_table.this.name
}

output "table_arn" {
  description = "DynamoDB table ARN."
  value       = aws_dynamodb_table.this.arn
}

output "table_index_arn_pattern" {
  description = "ARN pattern covering all GSIs on the table."
  value       = "${aws_dynamodb_table.this.arn}/index/*"
}
