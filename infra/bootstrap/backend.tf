# Bootstrap initially runs with local state to create the S3 state bucket.
# After the first `terraform apply`, you can optionally migrate bootstrap state
# into that bucket by uncommenting the block below (filling in your bucket name)
# and running: terraform init -migrate-state
#
# terraform {
#   backend "s3" {
#     bucket       = "release-radar-tfstate-<account_id>"
#     key          = "release-radar/bootstrap/terraform.tfstate"
#     region       = "eu-west-2"
#     encrypt      = true
#     use_lockfile = true
#   }
# }
