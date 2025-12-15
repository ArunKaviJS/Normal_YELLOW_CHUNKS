import os, json, traceback
from dotenv import load_dotenv
load_dotenv()

from mongo import fetch_requested_fields  # from your repo

def lambda_handler(event, context):
    try:
        user_id = event["userId"]
        cluster_id = event["clusterId"]
        # keep any extra fields (fileId, creditId, bucket, jobId)
        fields = fetch_requested_fields(user_id, cluster_id)
        return {**event, "fields": fields, "status": "ok"}
    except Exception as e:
        traceback.print_exc()
        return {"status": "error", "error": str(e)}
