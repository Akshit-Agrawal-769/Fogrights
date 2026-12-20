import os
import sys

import boto3
from botocore.exceptions import ClientError

REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
STACK_NAME = os.environ.get("STACK_NAME", "fogrights")
# Kept outside evidence/ so the probe does not trigger OnUploadFunction or create
# an orphan chain record in DynamoDB; bucket default retention still applies.
PROBE_KEY = os.environ.get("PROBE_KEY", "_lock_proof/probe.txt")


def _get_bucket_name() -> str:
    if os.environ.get("FOG_BUCKET"):
        return os.environ["FOG_BUCKET"]

    cfn = boto3.client("cloudformation", region_name=REGION)
    resp = cfn.describe_stacks(StackName=STACK_NAME)
    outputs = resp["Stacks"][0].get("Outputs", [])
    for out in outputs:
        if out.get("OutputKey") == "BucketName":
            return out["OutputValue"]

    raise RuntimeError(f"BucketName output not found on stack {STACK_NAME}")


def main() -> int:
    keep_probe = "--keep" in sys.argv or os.environ.get("KEEP_PROBE") == "1"
    bucket = _get_bucket_name()
    s3 = boto3.client("s3", region_name=REGION)

    put_res = s3.put_object(
        Bucket=bucket,
        Key=PROBE_KEY,
        Body=b"fogrights governance retention check",
        ContentType="text/plain",
    )
    version_id = put_res["VersionId"]
    head = s3.head_object(Bucket=bucket, Key=PROBE_KEY, VersionId=version_id)

    print(f"Bucket:          {bucket}")
    print(f"Key:             {PROBE_KEY}")
    print(f"VersionId:       {version_id}")
    print(f"ObjectLockMode:  {head.get('ObjectLockMode', 'NONE')}")
    print(f"RetainUntilDate: {head.get('ObjectLockRetainUntilDate', 'NONE')}")

    blocked = False
    try:
        s3.delete_object(Bucket=bucket, Key=PROBE_KEY, VersionId=version_id)
        print("ERROR: delete_object succeeded without bypass flag")
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        msg = exc.response.get("Error", {}).get("Message", "")
        print(f"Blocked as expected -> {code}: {msg}")
        blocked = code in ("AccessDenied", "InvalidRequest")

    if keep_probe:
        print("Keeping probe object (--keep / KEEP_PROBE=1).")
        return 0 if blocked else 1

    # Clean up with Governance bypass if allowed by your session.
    try:
        s3.delete_object(
            Bucket=bucket,
            Key=PROBE_KEY,
            VersionId=version_id,
            BypassGovernanceRetention=True,
        )
        versions = s3.list_object_versions(Bucket=bucket, Prefix=PROBE_KEY)
        for marker in versions.get("DeleteMarkers", []):
            if marker.get("Key") == PROBE_KEY:
                s3.delete_object(Bucket=bucket, Key=PROBE_KEY, VersionId=marker["VersionId"])
        print("Cleaned up probe object.")
    except ClientError as exc:
        print(f"Cleanup note: {exc.response.get('Error', {}).get('Message', exc)}")

    return 0 if blocked else 1


if __name__ == "__main__":
    sys.exit(main())