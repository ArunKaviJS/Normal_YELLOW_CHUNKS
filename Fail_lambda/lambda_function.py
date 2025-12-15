import os
import json
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime
from dotenv import load_dotenv
from mongo import delete_credit_record
load_dotenv()

# --- MongoDB Connection ---
MONGO_URI = os.getenv("MONGO_URI")
mongo_client = MongoClient(MONGO_URI)
db = mongo_client["yellow_chunks"]
col_files = db["tb_file_details"]

def lambda_handler(event, context):
    try:
        # --- Parse event safely ---
        if isinstance(event, str):
            event = json.loads(event)

        file_id = str(event.get("fileId", "")).strip()
        credit_id = str(event.get("creditId", "")).strip()
        error_message = event.get("errorMessage", "Unknown error")

        print(f"🟡 Incoming event: {json.dumps(event)}")
        print(f"🔹 Using MONGO_URI: {MONGO_URI}")
        print(f"🔹 File ID: {file_id}")

        if not file_id:
            raise ValueError("Missing 'fileId' in event")

        if not ObjectId.is_valid(file_id):
            raise ValueError(f"Invalid ObjectId: {file_id}")

        # --- Check connection ---
        mongo_client.admin.command("ping")
        print("✅ Mongo connection OK")

        # --- Check document exists ---
        existing = col_files.find_one({"_id": ObjectId(file_id)})
        if not existing:
            print(f"⚠️ No document found for _id: {file_id}")
            return {
                "status": "failed",
                "message": f"No document found for _id: {file_id}"
            }

        print(f"📄 Found document for file: {existing.get('fileName')}")

        # --- Update MongoDB ---
        result = col_files.update_one(
            {"_id": ObjectId(file_id)},
            {
                "$set": {
                    "processingStatus": "Failed",
                    "errorMessage": error_message,
                    "updatedAt": datetime.utcnow().isoformat() + "Z"
                }
            }
        )

        print(f"⚠️ Marked FAILED for file {file_id}, modified_count: {result.modified_count}")

        # --- Recheck updated document ---
        updated_doc = col_files.find_one({"_id": ObjectId(file_id)}, {"processingStatus": 1, "errorMessage": 1})
        print(f"✅ Updated doc: {updated_doc}")
        
        if credit_id:
            print(f"🗑️ Deleting credit record: {credit_id}")
            delete_credit_record(credit_id, file_id)   # <-- ✅ correct call
        else:
            print("ℹ️ No creditId provided, skipping credit delete.")

        return {
            "status": "failed",
            "fileId": file_id,
            "errorMessage": error_message,
            "modified_count": result.modified_count
        }

    except Exception as e:
        print(f"🔥 Error in mark_failed_lambda: {e}")
        return {
            "status": "failed",
            "error": str(e)
        }
