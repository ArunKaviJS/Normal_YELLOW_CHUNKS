from pymongo import MongoClient
from config import MONGO_URI, DB_NAME, FILE_DETAILS_COLLECTION, REQUESTED_FIELDS_COLLECTION, CREDIT_COLLECTION
from datetime import datetime, timezone
from uuid import uuid4
from bson import ObjectId
from typing import List, Dict, Any
import traceback  
import json
import re
from pymongo import ReturnDocument
from datetime import datetime
from pymongo.errors import DuplicateKeyError


# --- Initialize MongoDB Client ---
mongo_client = MongoClient(MONGO_URI)




def get_textract_job_collection():
    db = mongo_client[DB_NAME]
    return db["tb_textract_jobs"]

def try_claim_processing(col, file_id, owner):
    try:
        col.insert_one({
            "_id": file_id,  # 👈 _id becomes _id
            "owner": owner,
            "status": "CLAIMED",
            "jobId": None,
            "result": None,
            "attempts": 0,
            "createdAt": datetime.utcnow(),
            "updatedAt": datetime.utcnow()
        })
        print(f"✅ Claimed file {file_id}")
        return True
    except DuplicateKeyError:
        print(f"⚠️ File {file_id} already exists, reusing existing job.")
        return False

def fetch_job_record(file_id: str):
    col = get_textract_job_collection()
    return col.find_one({"_id": file_id})

def set_job_started(file_id: str, job_id: str):
    col = get_textract_job_collection()
    return col.find_one_and_update(
        {"_id": file_id},
        {"$set": {"jobId": job_id, "status": "IN_PROGRESS", "updatedAt": datetime.utcnow()},
         "$inc": {"attempts": 1}},
        return_document=ReturnDocument.AFTER
    )

def set_job_succeeded(file_id: str, result: dict, page_count: int):
    col = get_textract_job_collection()
    return col.find_one_and_update(
        {"_id": file_id},
        {"$set": {
            "status": "SUCCEEDED",
            "result": result,
            "page_count": page_count,
            "error": "None",
            "updatedAt": datetime.utcnow()
        }},
        return_document=ReturnDocument.AFTER
    )

def set_job_failed(file_id: str, error_msg: str):
    col = get_textract_job_collection()
    return col.find_one_and_update(
        {"_id": file_id},
        {"$set": {
            "status": "FAILED",
            "error": error_msg,
            "updatedAt": datetime.utcnow()
        }},
        return_document=ReturnDocument.AFTER
    )



def get_mongo_collection(collection_name):
    """Returns a MongoDB collection handle."""
    db = mongo_client[DB_NAME]
    return db[collection_name]


def fetch_requested_fields(user_id, cluster_id):
    """
    Fetch and normalize requested fields for a given user and cluster.
    - For 'fieldType' = 'field', return as-is.
    - For 'fieldType' = 'table', expand each subfield inside 'tableData' as individual entries
      with reference to their table name.
    """
    collection = get_mongo_collection("tb_clusters")

    query = {
        "userId": ObjectId(user_id),
        "_id": ObjectId(cluster_id)
    }

    projection = {"requestedFields": 1, "_id": 0}
    doc = collection.find_one(query, projection)

    if not doc:
        print(f"⚠️ No requested fields found for user {user_id}, cluster {cluster_id}")
        return []

    requested_fields = doc.get("requestedFields", [])
    normalized_fields = []

    for field in requested_fields:
        field_type = field.get("fieldType", "field")
        field_name = field.get("fieldName", "").strip()

        if not field_name:
            continue  # skip invalid fields

        if field_type == "field":
            # Direct field — add as is
            normalized_fields.append({
                "fieldType": "field",
                "fieldName": field_name,
                "fieldDatatype": field.get("fieldDatatype", "String"),
                "fieldDescription": field.get("fieldDescription", ""),
                "fieldExample": field.get("fieldExample", "")
            })

        elif field_type == "table":
            table_name = field_name
            table_data = field.get("tableData", [])

            if not table_data:
                print(f"⚠️ Table '{table_name}' has no columns defined.")
                continue

            for col in table_data:
                col_name = col.get("fieldName", "").strip()
                if not col_name:
                    continue

                normalized_fields.append({
                    "fieldType": "table",
                    "tableName": table_name,
                    "fieldName": col_name,
                    "fieldDatatype": col.get("fieldDatatype", "String"),
                    "fieldDescription": col.get("fieldDescription", ""),
                    "fieldExample": col.get("fieldExample", "")
                })

    
    return normalized_fields


# -------------------------------------
# Fetch extracted text (same as before)
# -------------------------------------
def fetch_extracted_text(user_id, cluster_id, file_id):
    collection = get_mongo_collection("tb_file_details")
    query = {
        "_id": ObjectId(file_id),
        "userId": ObjectId(user_id),
        "clusterId": ObjectId(cluster_id)
    }
    doc = collection.find_one(
        query,
        {
            "extractedField": 1,
            "originalS3File": 1,
            "pageCount": 1,
            "originalFile": 1,
            "normalized_data": 1
        },
    )
    if not doc:
        return None, None, None, None
    return (
        doc.get("extractedField"),
        doc.get("originalS3File"),
        doc.get("pageCount"),
        doc.get("normalized_data"),
    )



def mark_file_as_failed(doc_id):
    collection = get_mongo_collection(FILE_DETAILS_COLLECTION)
    collection.update_one({"_id": ObjectId(doc_id)}, {
        "$set": {
            "processingStatus": "Failed",
            "updatedAt": datetime.now(timezone.utc)
        }
    })

def update_job_status(job_id: str, status: str, summary: dict = None, message: str = None):
    """Insert or update job status."""
    collection = get_mongo_collection("job_status")
    doc = {
        "job_id": job_id,
        "status": status,
        "updatedAt": datetime.now(timezone.utc)
    }
    if summary:
        doc["summary"] = summary
    if message:
        doc["message"] = message

    collection.update_one({"job_id": job_id}, {"$set": doc}, upsert=True)


def fetch_job_status(job_id: str):
    """Retrieve job status by job_id."""
    collection = get_mongo_collection("job_status")
    return collection.find_one({"job_id": job_id}, {"_id": 0})  # Exclude internal _id








def update_extracted_values_to_mongo(
    user_id,
    cluster_id,
    doc_id,
    fields,
    extracted_field_list,
    full_text
):
    """
    Update extracted values to MongoDB.
    Groups table columns into { "fieldType": "table", "items": [ ... ] } format.
    """
    collection = get_mongo_collection("tb_file_details")
    filter_query = {"_id": ObjectId(doc_id)}

    field_data = {}
    table_columns = {}  # temp storage for grouping

    for idx, field in enumerate(fields):
        field_type = field.get("fieldType", "field")
        field_name = field.get("fieldName")
        table_name = field.get("tableName")
        value = extracted_field_list[idx] if idx < len(extracted_field_list) else "--"

        # Normalize all non-lists to list
        if not isinstance(value, list):
            value = [value]

        # --- Simple field ---
        if field_type == "field" or not field_type:
            field_data[field_name] = value

        # --- Table field ---
        elif field_type == "table" and table_name:
            if table_name not in table_columns:
                table_columns[table_name] = {}
            table_columns[table_name][field_name] = value

    # --- Build final structure ---
    final_update = {}

    # Add simple fields
    final_update.update(field_data)

    # Build tables
    for table_name, columns in table_columns.items():
        # Find max row count
        max_len = max((len(v) for v in columns.values()), default=0)

        # Build row-wise dicts
        items = []
        for i in range(max_len):
            row = {}
            for col_name, col_values in columns.items():
                row[col_name] = [col_values[i]] if i < len(col_values) else ["--"]
            items.append(row)

        final_update[table_name] = {
            "fieldType": "table",
            "items": items
        }

    # --- Safe text ---
    if not isinstance(full_text, str):
        full_text = json.dumps(full_text, ensure_ascii=False)

    update_query = {
        "$set": {
            "extractedValues": final_update,
            "updatedExtractedValues": final_update,
            "processingStatus": "Completed",
            "extractedText": full_text,
            "updatedAt": datetime.now(timezone.utc),
        }
    }

    result = collection.update_one(filter_query, update_query, upsert=True)
    print("✅ Extracted values stored successfully.")
    return {
        "status": "success" if result.modified_count > 0 else "no-change",
        "storedData": final_update
    }


def insert_debit_credit(user_id, cluster_id, field_id, credits_to_deduct, job_id, credit_id):
    """
    Update the credit record's 'updatedAt' timestamp by creditId.
    If no record found, returns 'not-found'.
    """
    collection = get_mongo_collection(CREDIT_COLLECTION)

    try:
        if not credit_id:
            print("⚠️ Missing creditId — cannot update credit record.")
            return {"status": "error", "message": "Missing creditId"}

        # Update only the timestamp
        result = collection.update_one(
            {"_id": ObjectId(credit_id)},
            {"$set": {"updatedAt": datetime.now(timezone.utc),"type":"debited"}}
        )

        if result.matched_count == 0:
            print(f"⚠️ No record found with creditId: {credit_id}")
            return {"status": "not-found", "message": f"No record found for creditId {credit_id}"}

        print(f"✅ Credit record {credit_id} updated successfully for user {user_id}")
        return {"status": "success", "message": f"Updated credit record {credit_id}"}

    except Exception as e:
        print(f"❌ Error updating credit record {credit_id}: {e}")
        traceback.print_exc()
        return {"status": "error", "message": str(e)}

def delete_credit_record(credit_id):
    """
    Delete a credit record from the CREDIT_COLLECTION using creditId.
    Returns a status dictionary.
    """
    collection = get_mongo_collection(CREDIT_COLLECTION)

    try:
        if not credit_id:
            print("⚠️ Missing creditId — cannot delete credit record.")
            return {"status": "error", "message": "Missing creditId"}

        result = collection.delete_one({"_id": ObjectId(credit_id)})

        if result.deleted_count == 0:
            print(f"⚠️ No credit record found with creditId: {credit_id}")
            return {"status": "not-found", "message": f"No record found for creditId {credit_id}"}

        print(f"✅ Credit record {credit_id} deleted successfully")
        return {"status": "success", "message": f"Deleted credit record {credit_id}"}

    except Exception as e:
        print(f"❌ Error deleting credit record {credit_id}: {e}")
        traceback.print_exc()
        return {"status": "error", "message": str(e)}