import json
import traceback
from azure_llm import AzureLLMAgent
from bson import ObjectId

from mongo import (
    fetch_requested_fields,
    fetch_extracted_text,
    mark_file_as_failed,
    extract_field_values_with_llm_forfields,
    update_debit_credit,
    update_job_status,
    get_mongo_collection,
    delete_credit_record,
    extract_table_fields_with_llm,
    update_extraction_results_to_mongo,
    extract_all_fields_and_tables,
    update_extraction_results_to_mongo_single
)
from utils import (
    split_fields_by_type,
    structure_textract_text,
    format_table_block,
    normalize_textract_output,
    format_normalized_data,
    combine_structured_tables,
    extract_structure_tables,
    process_each_page_with_llm,
    split_pages_from_normalized_data,
    split_lines_and_tables
)
from typing import List, Dict
import re

def lambda_handler(event, context):
    print("📥 Input Event:", json.dumps(event, indent=2))

    user_id = event.get("userId")
    cluster_id = event.get("clusterId")
    file_id = event.get("fileId")
    credit_id = event.get("creditId")
    fields = event.get("fields", [])
    page_count = event.get("page_count", 0)
    filename = event.get("filename", "unknown")
    raw_normalized_data = event.get("normalized_data", "")
    
    file_oid = ObjectId(file_id)
    user_oid = ObjectId(user_id)
    cluster_oid = ObjectId(cluster_id)
    credit_oid = ObjectId(credit_id)
    

    try:
        try:
            agent = AzureLLMAgent()

            fields = fetch_requested_fields(user_id, cluster_id)
            print('*****')
            print(fields)
            print('*****')

            field, table = split_fields_by_type(fields)

            print("field =", field)
            print("\ntable =", table)
            print('*****')
            print(raw_normalized_data)
            print('******')
            structured = format_normalized_data(raw_normalized_data)
            print("✅ Proceeding with structured chunkr result ...")
            print(structured)

            try:
                normalized_data = structure_textract_text(structured)
                print("******* re-structured ****")
                print(normalized_data)
            except Exception as e:
                print("❌ Error in structure_textract_text:", e)
                normalized_data = structured

            
            print("Working with combined tables and lines as single input for llm")
            
                
            

            
            final_result = extract_all_fields_and_tables(fields, structured, agent)

            print("===== FINAL EXTRACTION RESULT =====")
            print(final_result)  

        except Exception as e:
            print("❌ Error occurred during extraction pipeline:", str(e))
            import traceback
            traceback.print_exc()
            if credit_id:
                    print(f"💳 Deleting credit record {credit_id} due to MongoDB update failure")
                    delete_credit_record(credit_oid,file_oid)


            

            
        # Step 6: Save extracted values to MongoDB
        
        try:
            
            update_extraction_results_to_mongo_single(
                                            user_id,
                                            cluster_id,
                                            file_id,
                                            final_result,
                                            normalized_data
                                        )
            
        except Exception as e:
            print("❌ Failed to update values to MongoDB:", str(e))
            traceback.print_exc()
            if credit_id:
                print(f"💳 Deleting credit record {credit_id} due to MongoDB update failure")
                delete_credit_record(credit_oid,file_oid)


       
        # Step 6️⃣: Deduct credits for this run
        try:
            print(f"💳 Updating credits → User: {user_id}, Cluster: {cluster_id}, File: {file_id}")
            update_debit_credit(user_oid, cluster_oid, file_oid, page_count, None, credit_oid)
        except Exception as e:
            print("⚠️ insert_debit_credit failed:", str(e))
            traceback.print_exc()

        # Step 7️⃣: Update job summary
        summary = {
            "file": filename,
            "pageCount": page_count,
            "status": "success"
        }
        update_job_status(file_id, status="success", summary=summary)

        print(f"✅ File {file_id} processed successfully")
        return {"status": "success", "summary": summary}

    except Exception as e:
        print("❌ Unexpected error:", str(e))
        traceback.print_exc()
        mark_file_as_failed(file_id)

        update_job_status(file_id, status="error", message=str(e))

        if credit_id:
                print(f"💳 Deleting credit record {credit_id} due to MongoDB update failure")
                delete_credit_record(credit_oid,file_oid)
                
        return {"status": "failed", "error": str(e)}
