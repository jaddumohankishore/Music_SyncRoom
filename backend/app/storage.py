import mimetypes
import os
import secrets
from pathlib import Path

from botocore.client import Config
import boto3

BASE_DIR = Path(__file__).resolve().parent.parent
LOCAL_UPLOAD_DIR = BASE_DIR / "uploads"
LOCAL_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

STORAGE_MODE = os.getenv("STORAGE_MODE", "local").lower()
S3_BUCKET = os.getenv("S3_BUCKET", "")
S3_REGION = os.getenv("S3_REGION", "")
S3_ENDPOINT_URL = os.getenv("S3_ENDPOINT_URL", "")
S3_ACCESS_KEY_ID = os.getenv("S3_ACCESS_KEY_ID", "")
S3_SECRET_ACCESS_KEY = os.getenv("S3_SECRET_ACCESS_KEY", "")
S3_URL_EXPIRES = int(os.getenv("S3_URL_EXPIRES", "86400"))


def _s3_client():
    if not all([S3_BUCKET, S3_REGION, S3_ENDPOINT_URL, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY]):
        raise RuntimeError("S3 storage is enabled but S3 configuration is incomplete")
    return boto3.client(
        "s3",
        region_name=S3_REGION,
        endpoint_url=S3_ENDPOINT_URL,
        aws_access_key_id=S3_ACCESS_KEY_ID,
        aws_secret_access_key=S3_SECRET_ACCESS_KEY,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def validate_config():
    if STORAGE_MODE not in {"local", "s3"}:
        raise RuntimeError("STORAGE_MODE must be 'local' or 's3'")
    if STORAGE_MODE == "s3":
        _s3_client()


def save_upload(source_path: Path, original_filename: str, content_type: str | None, owner_id: int) -> str:
    ext = Path(original_filename or "").suffix.lower()
    key = f"users/{owner_id}/{secrets.token_hex(16)}{ext}"
    if STORAGE_MODE == "local":
        destination = LOCAL_UPLOAD_DIR / Path(key).name
        source_path.replace(destination)
        return str(destination)

    client = _s3_client()
    extra = {"ContentType": content_type or mimetypes.guess_type(original_filename)[0] or "application/octet-stream"}
    with source_path.open("rb") as handle:
        client.upload_fileobj(handle, S3_BUCKET, key, ExtraArgs=extra)
    source_path.unlink(missing_ok=True)
    return key


def public_url(stored_path: str) -> str:
    if STORAGE_MODE == "local":
        return f"/uploads/{Path(stored_path).name}"
    client = _s3_client()
    return client.generate_presigned_url(
        "get_object",
        Params={"Bucket": S3_BUCKET, "Key": stored_path},
        ExpiresIn=S3_URL_EXPIRES,
    )


def delete(stored_path: str) -> None:
    if not stored_path:
        return
    if STORAGE_MODE == "local":
        Path(stored_path).unlink(missing_ok=True)
        return
    _s3_client().delete_object(Bucket=S3_BUCKET, Key=stored_path)
