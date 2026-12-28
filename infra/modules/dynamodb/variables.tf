variable "table_name" {
  description = "DynamoDB single-table name."
  type        = string
}

variable "deletion_protection" {
  description = "Enable DynamoDB deletion protection."
  type        = bool
  default     = true
}
