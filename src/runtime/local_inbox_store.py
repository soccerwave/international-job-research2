"""R2 transport restricted to a dedicated local-inbox bucket.

Credentials must be bucket-scoped; the production state bucket is forbidden.
No production credentials or state-store fallback.
"""
import os
import re

class InboxStore:
    def __init__(self, client, bucket, production_bucket):
        if not bucket or not production_bucket or bucket == production_bucket:
            raise ValueError("A separate inbox bucket is required")
        self.client = client
        self.bucket = bucket

    @classmethod
    def from_env(cls):
        import boto3
        from botocore.config import Config
        endpoint = os.environ["LOCAL_INBOX_R2_ENDPOINT"]
        if not endpoint.startswith("https://"):
            raise ValueError("HTTPS required")
        client = boto3.client("s3", endpoint_url=endpoint,
            aws_access_key_id=os.environ["LOCAL_INBOX_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["LOCAL_INBOX_SECRET_ACCESS_KEY"],
            region_name="auto", config=Config(connect_timeout=5, read_timeout=15, retries={"total_max_attempts": 1}))
        return cls(client, os.environ["LOCAL_INBOX_BUCKET"], os.environ["R2_BUCKET"])

    def put_verified(self, key, payload):
        if not re.fullmatch(r"local-inbox/v1/(euraxess|unijobs)/[0-9a-f]{32}-[0-9a-f]{64}\.json", key):
            raise ValueError("Invalid inbox key")
        from hashlib import sha256
        if key.rsplit("-", 1)[-1] != sha256(payload).hexdigest() + ".json":
            raise ValueError("Payload digest mismatch")
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=payload,
                ContentType="application/json", IfNoneMatch="*")
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if str(code) not in {"PreconditionFailed", "412"}:
                raise
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        try:
            actual = body.read()
        finally:
            body.close()
        if actual != payload:
            raise RuntimeError("Remote integrity check failed")
