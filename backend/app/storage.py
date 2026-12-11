import hashlib
import os
from pathlib import Path
from functools import lru_cache
import boto3
from .db import add, assets, one
from .performance import measure


@lru_cache
def s3():
    return boto3.client("s3", endpoint_url=os.getenv("S3_ENDPOINT"))


def put(c, org, data, mime):
    digest = hashlib.sha256(data).hexdigest()
    key = f"{org}/{digest[:2]}/{digest}"
    prior = one(c, assets, assets.c.object_key == key)
    local_mode = os.getenv("STORAGE_BACKEND", "local") != "s3"
    root = Path(os.getenv("LOCAL_ASSET_ROOT", Path(__file__).resolve().parents[1] / "data" / "assets")) if local_mode else None
    if root:
        path = root / key
        if prior and path.is_file():
            return prior["id"]
        path.parent.mkdir(parents=True, exist_ok=True)
        from tempfile import NamedTemporaryFile

        with measure("image_file_write_seconds"):
            with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                tmp.write(data)
            os.replace(tmp.name, path)
    else:
        if prior:
            return prior["id"]
        s3().put_object(Bucket=os.environ["S3_BUCKET"], Key=key, Body=data, ContentType=mime)
    if prior:
        return prior["id"]
    # Concurrent jobs can generate identical crops or renders.
    from sqlalchemy.exc import IntegrityError

    try:
        with c.begin_nested():
            return add(c, assets, org_id=org, object_key=key, sha256=digest, mime=mime)
    except IntegrityError:
        existing = one(c, assets, assets.c.object_key == key)
        if existing is None:
            raise
        return existing["id"]


def read(asset):
    local_mode = os.getenv("STORAGE_BACKEND", "local") != "s3"
    root = Path(os.getenv("LOCAL_ASSET_ROOT", Path(__file__).resolve().parents[1] / "data" / "assets")) if local_mode else None
    if root:
        with measure("asset_read_seconds"):
            return (root / asset["object_key"]).read_bytes()
    with measure("asset_read_seconds"):
        return s3().get_object(Bucket=os.environ["S3_BUCKET"], Key=asset["object_key"])["Body"].read()
