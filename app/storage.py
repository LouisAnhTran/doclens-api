"""File storage. Only this module knows it is S3, so it can be swapped for Google Cloud Storage."""

from functools import lru_cache

import boto3
from anyio import to_thread
from botocore.config import Config
from botocore.exceptions import ClientError

from app.config import get_settings


class Storage:
    def __init__(self, client, bucket: str):
        self._client = client
        self._bucket = bucket

    async def ensure_bucket(self) -> None:
        def run():
            try:
                self._client.head_bucket(Bucket=self._bucket)
            except ClientError as error:
                if error.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
                    raise
                self._client.create_bucket(Bucket=self._bucket)

        await to_thread.run_sync(run)

    async def check(self) -> None:
        await to_thread.run_sync(lambda: self._client.head_bucket(Bucket=self._bucket))

    async def put(self, key: str, data: bytes, mime_type: str) -> None:
        await to_thread.run_sync(
            lambda: self._client.put_object(
                Bucket=self._bucket, Key=key, Body=data, ContentType=mime_type
            )
        )

    async def get(self, key: str) -> bytes:
        return await to_thread.run_sync(
            lambda: self._client.get_object(Bucket=self._bucket, Key=key)["Body"].read()
        )

    async def delete_prefix(self, prefix: str) -> None:
        def run():
            pages = self._client.get_paginator("list_objects_v2").paginate(
                Bucket=self._bucket, Prefix=prefix
            )
            for page in pages:
                for item in page.get("Contents", []):
                    self._client.delete_object(Bucket=self._bucket, Key=item["Key"])

        await to_thread.run_sync(run)


@lru_cache
def get_storage() -> Storage:
    s = get_settings()
    client = boto3.client(
        "s3",
        endpoint_url=s.s3_endpoint,
        aws_access_key_id=s.s3_access_key.get_secret_value(),
        aws_secret_access_key=s.s3_secret_key.get_secret_value(),
        region_name="us-east-1",
        config=Config(
            connect_timeout=5,
            read_timeout=30,
            retries={"max_attempts": 2},
            s3={"addressing_style": "path"},
        ),
    )
    return Storage(client, s.s3_bucket)
