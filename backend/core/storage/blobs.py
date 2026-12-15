import asyncio
import hashlib
import hmac
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

from backend import telemetry as tel
from packages.contracts.domain import BlobRef
from packages.contracts.sql import sha256_bytes

BINARY = "application/octet-stream"


def digest(value):
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("Invalid SHA-256")
    return value


def staging(key):
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", key) or any(
        p in ("", ".", "..") for p in key.split("/")
    ):
        raise ValueError("Invalid staging key")
    return key if key.startswith("uploads/") else "uploads/" + key


def verify(data, expected):
    if sha256_bytes(data) != digest(expected):
        tel.metrics.inc("ledger_storage_checksum_failures_total")
        tel.emit("storage.checksum", "checksum_mismatch", fields={"bytes": len(data)})
        raise ValueError("Blob checksum mismatch")
    return data


def publish(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise ValueError("Immutable object already exists")
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class Store:
    backend_name = "local"

    async def put_bytes(self, data: bytes, *, content_type=BINARY):
        key = sha256_bytes(data)
        with tel.timer("storage.put", backend=self.backend_name) as st:
            st["fields"]["bytes"] = len(data)
            if os.getenv("USE_DURABLE_WORKFLOWS") == "1":
                from backend.workflows.runner import connect
                # GC holds the exclusive counterpart until physical removal completes.
                async with connect() as conn:
                    await conn.execute("SELECT pg_advisory_xact_lock_shared(38004)")
                    await conn.execute("""INSERT INTO blob_leases VALUES (%s,now()+interval '1 hour')
                        ON CONFLICT (digest) DO UPDATE SET expires=excluded.expires""", (key,))
            await asyncio.to_thread(self.write, key, data, content_type)
            tel.metrics.inc("ledger_storage_bytes_total", len(data), op="storage.put", backend=self.backend_name)
        return BlobRef(
            sha256=key,
            storage_uri=self.uri(key),
            byte_size=len(data),
            content_type=content_type,
        )

    async def get_bytes(self, sha256):
        with tel.timer("storage.get", backend=self.backend_name) as st:
            try:
                raw = verify(await asyncio.to_thread(self.read, digest(sha256)), sha256)
                st["fields"]["bytes"] = len(raw)
                tel.metrics.inc("ledger_storage_bytes_total", len(raw), op="storage.get", backend=self.backend_name)
                return raw
            except ValueError:
                st["outcome"] = "checksum_mismatch"
                raise
            except Exception:
                st["outcome"] = "dependency_error"
                raise

    async def promote(self, object_key, sha256, *, content_type=BINARY):
        data = await asyncio.to_thread(self.read, staging(object_key))
        return await self.put_bytes(verify(data, sha256), content_type=content_type)

    async def presign_get(self, sha256, *, expires_seconds=900):
        return self.sign("GET", digest(sha256), "", expires_seconds)

    async def presign_put(self, object_key, *, content_type, expires_seconds=900):
        return self.sign("PUT", staging(object_key), content_type, expires_seconds)


class LocalBlobStore(Store):
    def __init__(self, root, *, secret=None, base_url="http://localhost:8000"):
        self.root = Path(root).resolve()
        self.secret = secret
        self.base_url = base_url.rstrip("/")

    def uri(self, key):
        return (self.root / key).as_uri()

    def read(self, key):
        return (self.root / key).read_bytes()

    def write(self, key, data, content_type):
        publish(self.root / key, data)

    async def exists(self, sha256):
        return await asyncio.to_thread((self.root / digest(sha256)).is_file)

    def signature(self, method, key, mime, exp):
        if not self.secret:
            raise ValueError("Set BLOB_SIGNING_KEY for signed local URLs")
        msg = f"{method}\n{key}\n{mime}\n{exp}".encode()
        return hmac.digest(self.secret.encode(), msg, hashlib.sha256).hex()

    def sign(self, method, key, mime, ttl):
        exp = int(time.time()) + ttl
        query = urlencode({"exp": exp, "sig": self.signature(method, key, mime, exp)})
        return f"{self.base_url}/_blobs/{key}?{query}"


class R2BlobStore(Store):
    backend_name = "r2"

    def __init__(self, bucket, client):
        self.bucket = bucket
        self.client = client

    def uri(self, key):
        return f"r2://{self.bucket}/{key}"

    def read(self, key):
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def write(self, key, data, content_type):
        from botocore.exceptions import ClientError

        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
                IfNoneMatch="*",
            )
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                tel.metrics.inc("ledger_storage_retries_total", backend="r2", outcome="dependency_error")
                raise
            tel.metrics.inc("ledger_storage_retries_total", backend="r2", outcome="ok")
            verify(self.read(key), key)

    async def exists(self, sha256):
        from botocore.exceptions import ClientError

        try:
            await asyncio.to_thread(
                self.client.head_object, Bucket=self.bucket, Key=digest(sha256)
            )
            return True
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
            return False

    def sign(self, method, key, mime, ttl):
        params = {"Bucket": self.bucket, "Key": key}
        if method == "PUT":
            params["ContentType"] = mime
        return self.client.generate_presigned_url(
            method.lower() + "_object", Params=params, ExpiresIn=ttl
        )


def blob_store():
    mode = os.getenv("STORAGE_MODE", "local")
    if mode == "local":
        return LocalBlobStore(
            os.getenv("BLOB_ROOT", ".local-blobs"),
            secret=os.getenv("BLOB_SIGNING_KEY"),
            base_url=os.getenv("PUBLIC_URL", "http://localhost:8000"),
        )
    if mode != "r2":
        raise ValueError("Unknown STORAGE_MODE")

    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        region_name="auto",
        endpoint_url=os.environ["R2_ENDPOINT"],
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        config=Config(
            signature_version="s3v4", request_checksum_calculation="when_required"
        ),
    )
    return R2BlobStore(os.environ["R2_BUCKET"], client)
