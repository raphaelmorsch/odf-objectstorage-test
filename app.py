import io
import os
import time

import boto3
import urllib3
from botocore.exceptions import ClientError, EndpointConnectionError

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "odf-objectstorage-test-key")

# OBC-generated ConfigMap injects BUCKET_NAME, BUCKET_HOST, BUCKET_PORT, BUCKET_REGION.
# OBC-generated Secret injects AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY.
BUCKET_NAME = os.environ.get("BUCKET_NAME", "")
BUCKET_HOST = os.environ.get("BUCKET_HOST", "s3.openshift-storage.svc")
BUCKET_PORT = os.environ.get("BUCKET_PORT", "443")
AWS_ACCESS_KEY_ID = os.environ.get("AWS_ACCESS_KEY_ID", "")
AWS_SECRET_ACCESS_KEY = os.environ.get("AWS_SECRET_ACCESS_KEY", "")
S3_USE_SSL = os.environ.get("S3_USE_SSL", "true").lower() == "true"
S3_VERIFY_SSL = os.environ.get("S3_VERIFY_SSL", "false").lower() == "true"


def get_s3_client():
    scheme = "https" if S3_USE_SSL else "http"
    endpoint = f"{scheme}://{BUCKET_HOST}:{BUCKET_PORT}"
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=AWS_ACCESS_KEY_ID,
        aws_secret_access_key=AWS_SECRET_ACCESS_KEY,
        region_name=os.environ.get("BUCKET_REGION", "us-east-1"),
        verify=S3_VERIFY_SSL,
    )


def human_size(nbytes):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(nbytes) < 1024:
            return f"{nbytes:.1f} {unit}"
        nbytes /= 1024
    return f"{nbytes:.1f} PB"


def list_objects():
    try:
        s3 = get_s3_client()
        objects = []
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=BUCKET_NAME):
            for obj in page.get("Contents", []):
                objects.append({
                    "name": obj["Key"],
                    "size": obj["Size"],
                    "size_human": human_size(obj["Size"]),
                    "modified": obj["LastModified"].strftime("%Y-%m-%d %H:%M:%S"),
                })
        return sorted(objects, key=lambda x: x["name"])
    except Exception:
        return []


def get_bucket_stats():
    """Summarise bucket contents (object count + total size)."""
    try:
        s3 = get_s3_client()
        total_size = 0
        count = 0
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=BUCKET_NAME):
            for obj in page.get("Contents", []):
                total_size += obj["Size"]
                count += 1
        return {
            "object_count": count,
            "total_size": total_size,
            "total_size_human": human_size(total_size),
        }
    except Exception:
        return None


@app.route("/")
def index():
    objects = list_objects()
    stats = get_bucket_stats()
    return render_template(
        "index.html",
        files=objects,
        stats=stats,
        bucket_name=BUCKET_NAME,
        human_size=human_size,
    )


@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        flash("No file selected.", "error")
        return redirect(url_for("index"))

    uploaded = request.files["file"]
    if uploaded.filename == "":
        flash("No file selected.", "error")
        return redirect(url_for("index"))

    try:
        s3 = get_s3_client()
        s3.upload_fileobj(uploaded.stream, BUCKET_NAME, uploaded.filename)
        flash(f"Uploaded '{uploaded.filename}' successfully.", "success")
    except Exception as exc:
        flash(f"Upload failed: {exc}", "error")
    return redirect(url_for("index"))


@app.route("/generate", methods=["POST"])
def generate():
    """Generate a test object of a given size (in KB) to exercise writes."""
    size_kb = int(request.form.get("size_kb", 64))
    filename = request.form.get("filename") or f"testfile-{int(time.time())}.bin"

    try:
        s3 = get_s3_client()
        chunk = os.urandom(1024)
        body = io.BytesIO(chunk * size_kb)
        s3.upload_fileobj(body, BUCKET_NAME, filename)
        flash(f"Generated '{filename}' ({size_kb} KB).", "success")
    except Exception as exc:
        flash(f"Generate failed: {exc}", "error")
    return redirect(url_for("index"))


@app.route("/download/<path:filename>")
def download(filename):
    try:
        s3 = get_s3_client()
        obj = s3.get_object(Bucket=BUCKET_NAME, Key=filename)
        return Response(
            obj["Body"].iter_chunks(),
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Type": obj.get("ContentType", "application/octet-stream"),
                "Content-Length": str(obj["ContentLength"]),
            },
        )
    except Exception as exc:
        flash(f"Download failed: {exc}", "error")
        return redirect(url_for("index"))


@app.route("/delete/<path:filename>", methods=["POST"])
def delete(filename):
    try:
        s3 = get_s3_client()
        s3.delete_object(Bucket=BUCKET_NAME, Key=filename)
        flash(f"Deleted '{filename}'.", "success")
    except Exception as exc:
        flash(f"Delete failed: {exc}", "error")
    return redirect(url_for("index"))


@app.route("/health")
def health():
    try:
        s3 = get_s3_client()
        s3.head_bucket(Bucket=BUCKET_NAME)
        return jsonify({"status": "healthy", "bucket": BUCKET_NAME}), 200
    except (ClientError, EndpointConnectionError, Exception) as exc:
        return jsonify({"status": "degraded", "error": str(exc)}), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
