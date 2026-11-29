from ddf.infra.s3 import S3Client, S3Config

s3_config = S3Config()  # type: ignore
s3_client = S3Client(s3_config)

__all__ = ["s3_client"]
