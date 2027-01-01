# S3 archive, Glue Data Catalog metadata, and Athena workgroup for summary
# pipeline analysis. The news store Lambda (news_store.tf) writes one NDJSON
# object per stored article under summarized/v3/dt=YYYY-MM-DD/<article_id>.json
# after the backend internal API returns 2xx, and analysts query the archive
# through Athena without touching the dev PostgreSQL instance.
#
# Glue Data Catalog is used only as a table metastore (no ETL jobs or
# crawlers), and partition projection resolves dt partitions from the prefix
# template without MSCK REPAIR TABLE.

resource "aws_s3_bucket" "summary_archive" {
  bucket = "${var.project}-${var.stage}-summary-archive-${local.account_id}"

  tags = {
    Name = "${var.project}-${var.stage}-summary-archive"
  }
}

resource "aws_s3_bucket_public_access_block" "summary_archive" {
  bucket = aws_s3_bucket.summary_archive.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "summary_archive" {
  bucket = aws_s3_bucket.summary_archive.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "summary_archive" {
  bucket = aws_s3_bucket.summary_archive.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Only Athena query results expire; archived summaries under summarized/ and
# legacy backups under legacy/ are kept indefinitely.
resource "aws_s3_bucket_lifecycle_configuration" "summary_archive" {
  bucket = aws_s3_bucket.summary_archive.id

  rule {
    id     = "expire-athena-results"
    status = "Enabled"

    filter {
      prefix = "athena-results/"
    }

    expiration {
      days = 30
    }
  }
}

resource "aws_glue_catalog_database" "summary_archive" {
  name        = "${var.project}_${var.stage}_summary_archive"
  description = "Summary pipeline archive and analysis tables (${var.stage})."

  tags = {
    Name = "${var.project}-${var.stage}-summary-archive-db"
  }
}

# One JSON object per article, written by summary-pipeline/storer/storer/handler.py.
# Timestamps stay as ISO 8601 UTC strings because OpenX JsonSerDe rejects the
# T/Z format in timestamp columns; query them with from_iso8601_timestamp().
# The full original SQS message is kept as a JSON string in `message` so schema
# additions do not require altering the Glue table.
resource "aws_glue_catalog_table" "summarized_v3" {
  name          = "summarized_v3"
  database_name = aws_glue_catalog_database.summary_archive.name
  description   = "Archived v3 summary results with per-attempt line verification details."
  table_type    = "EXTERNAL_TABLE"

  parameters = {
    "classification"              = "json"
    "EXTERNAL"                    = "TRUE"
    "projection.enabled"          = "true"
    "projection.dt.type"          = "date"
    "projection.dt.format"        = "yyyy-MM-dd"
    "projection.dt.range"         = "2026-12-01,NOW+1DAY"
    "projection.dt.interval"      = "1"
    "projection.dt.interval.unit" = "DAYS"
    "storage.location.template"   = "s3://${aws_s3_bucket.summary_archive.bucket}/summarized/v3/dt=$${dt}/"
  }

  partition_keys {
    name = "dt"
    type = "string"
  }

  storage_descriptor {
    location      = "s3://${aws_s3_bucket.summary_archive.bucket}/summarized/v3/"
    input_format  = "org.apache.hadoop.mapred.TextInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat"

    ser_de_info {
      name                  = "json"
      serialization_library = "org.openx.data.jsonserde.JsonSerDe"
      parameters = {
        "case.insensitive"      = "true"
        "ignore.malformed.json" = "true"
      }
    }

    columns {
      name = "news_card_id"
      type = "bigint"
    }

    columns {
      name = "article_id"
      type = "string"
    }

    columns {
      name = "summarized_at"
      type = "string"
    }

    columns {
      name = "stored_at"
      type = "string"
    }

    columns {
      name = "published_at"
      type = "string"
    }

    columns {
      name = "category"
      type = "string"
    }

    columns {
      name = "site_name"
      type = "string"
    }

    columns {
      name = "url"
      type = "string"
    }

    columns {
      name = "char_count"
      type = "int"
    }

    columns {
      name = "schema_version"
      type = "int"
    }

    columns {
      name = "model"
      type = "string"
    }

    columns {
      name = "prompt_version"
      type = "int"
    }

    columns {
      name = "prompt_tokens"
      type = "int"
    }

    columns {
      name = "completion_tokens"
      type = "int"
    }

    columns {
      name = "verifier_model"
      type = "string"
    }

    columns {
      name = "verifier_version"
      type = "int"
    }

    columns {
      name = "status"
      type = "string"
    }

    columns {
      name = "attempts"
      type = "int"
    }

    columns {
      name = "selected_attempt"
      type = "int"
    }

    columns {
      name = "match_mode"
      type = "string"
    }

    columns {
      name = "lines"
      type = "array<struct<attempt:int,selected:boolean,line:int,text:string,evidence:array<string>,score:double,passed:boolean,quote_match:string>>"
    }

    columns {
      name = "message"
      type = "string"
    }
  }
}

resource "aws_athena_workgroup" "summary_archive" {
  name        = "${var.project}-${var.stage}-summary-archive"
  description = "Athena workgroup for querying the summary pipeline archive (${var.stage})."

  configuration {
    enforce_workgroup_configuration    = true
    publish_cloudwatch_metrics_enabled = false
    bytes_scanned_cutoff_per_query     = 1073741824

    result_configuration {
      output_location = "s3://${aws_s3_bucket.summary_archive.bucket}/athena-results/"

      encryption_configuration {
        encryption_option = "SSE_S3"
      }
    }
  }

  tags = {
    Name = "${var.project}-${var.stage}-summary-archive"
  }
}
