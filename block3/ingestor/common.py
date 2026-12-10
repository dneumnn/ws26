"""Shared configuration for the platform jobs (S3 client for RustFS, bucket names)."""
import os

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

S3_ENDPOINT = os.environ["S3_ENDPOINT"]
BRONZE_BUCKET = os.environ.get("BRONZE_BUCKET", "bronze")
SILVER_BUCKET = os.environ.get("SILVER_BUCKET", "silver")


def s3_client():
    # RustFS needs path-style addressing (http://rustfs:9000/<bucket>/<key>)
    return boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT,
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        config=Config(s3={"addressing_style": "path"}),
    )


def ensure_buckets(s3, *buckets):
    for bucket in buckets:
        try:
            s3.head_bucket(Bucket=bucket)
        except ClientError:
            s3.create_bucket(Bucket=bucket)
            print(f"Created bucket '{bucket}'.")


def list_keys(s3, bucket, prefix=""):
    """All keys below prefix (paginated: list_objects_v2 returns at most 1,000 per call)."""
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            yield obj["Key"]
