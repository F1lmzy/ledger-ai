import io
from urllib.parse import urlsplit

import boto3
import pytest
from botocore.config import Config
from botocore.stub import Stubber

from backend.core.storage import R2BlobStore
from packages.contracts.sql import sha256_bytes


@pytest.mark.asyncio
async def test_r2():
    client = boto3.client(
        "s3",
        region_name="auto",
        endpoint_url="https://example.invalid",
        aws_access_key_id="test",
        aws_secret_access_key="test",
        config=Config(signature_version="s3v4"),
    )
    store = R2BlobStore("bucket", client)
    data = b"fixture"
    sha = sha256_bytes(data)
    params = {"Bucket": "bucket", "Key": sha}
    with Stubber(client) as stub:
        stub.add_client_error(
            "head_object", "NotFound", http_status_code=404, expected_params=params
        )
        stub.add_response(
            "put_object",
            {},
            dict(**params, Body=data, ContentType="text/plain", IfNoneMatch="*"),
        )
        stub.add_response("get_object", {"Body": io.BytesIO(data)}, params)
        assert not await store.exists(sha)
        ref = await store.put_bytes(data, content_type="text/plain")
        assert ref.storage_uri == "r2://bucket/" + sha
        assert await store.get_bytes(sha) == data
        stub.assert_no_pending_responses()
    url = urlsplit(await store.presign_put(sha, content_type="text/plain"))
    assert url.path.endswith("/uploads/" + sha)
    assert "X-Amz-Expires=900" in url.query
