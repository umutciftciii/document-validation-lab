"""S3 uyumlu nesne deposu bağlantısı.

`python -m docflow_core.storage` yerel ortamda bucket'ı oluşturur; varsa dokunmaz.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Any, BinaryIO
from uuid import UUID

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from docflow_core.settings import Settings, get_settings


def make_client(settings: Settings, *, timeout: float = 10, attempts: int = 3) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key.get_secret_value(),
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name="us-east-1",
        config=Config(
            connect_timeout=timeout,
            read_timeout=timeout,
            retries={"total_max_attempts": attempts},
            s3={"addressing_style": "path"},
            proxies={},
        ),
    )


def document_prefix(tenant_id: UUID, document_id: UUID) -> str:
    """Belgenin bütün nesneleri bunun altındadır; silme buna dayanır."""
    return f"{tenant_id}/{document_id}/"


def original_key(tenant_id: UUID, document_id: UUID) -> str:
    return f"{document_prefix(tenant_id, document_id)}original"


def page_key(tenant_id: UUID, document_id: UUID, page: int) -> str:
    return f"{document_prefix(tenant_id, document_id)}pages/{page}.png"


class StorageUnavailable(Exception):
    """Nesne deposu isteği tamamlayamadı."""


class ObjectStore:
    """Uygulamanın gördüğü depo arayüzü. İstemci iş parçacıkları arasında paylaşılabilir."""

    def __init__(self, settings: Settings) -> None:
        self.client = make_client(settings)
        self.bucket = settings.s3_bucket

    def put(self, key: str, body: BinaryIO, mime_type: str) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType=mime_type)
        except (BotoCoreError, ClientError) as error:
            raise StorageUnavailable from error

    def download(self, key: str, target: BinaryIO) -> None:
        try:
            body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
            for chunk in body.iter_chunks(1024 * 1024):
                target.write(chunk)
        except (BotoCoreError, ClientError) as error:
            raise StorageUnavailable from error

    def delete(self, key: str) -> None:
        """Olmayan anahtarı silmek hata değildir."""
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as error:
            raise StorageUnavailable from error

    def walk(self, prefix: str) -> Iterator[tuple[str, datetime]]:
        """Önekin altındaki anahtarlar ve son değişme zamanları."""
        pages = self.client.get_paginator("list_objects_v2")
        try:
            for page in pages.paginate(Bucket=self.bucket, Prefix=prefix):
                for item in page.get("Contents", []):
                    yield item["Key"], item["LastModified"]
        except (BotoCoreError, ClientError) as error:
            raise StorageUnavailable from error

    def delete_prefix(self, prefix: str) -> None:
        """Altında nesne kalmayınca döner."""
        for _ in range(3):
            keys = [key for key, _ in self.walk(prefix)]
            if not keys:
                return
            for key in keys:
                self.delete(key)
        raise StorageUnavailable


def ensure_bucket(client: Any, bucket: str) -> None:
    try:
        client.head_bucket(Bucket=bucket)
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        client.create_bucket(Bucket=bucket)


if __name__ == "__main__":
    ensure_bucket(make_client(get_settings()), get_settings().s3_bucket)
