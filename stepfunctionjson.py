{
  "Comment": "Step Function: Read S3 JSON -> Process Multiple Files Independently (No Success Lambda, failures handled individually)",
  "StartAt": "ReadFilesFromS3",
  "States": {
    "ReadFilesFromS3": {
      "Type": "Task",
      "Resource": "arn:aws:lambda:ap-south-1:640168441407:function:YC-dev-sfn-read_s3_file_lambda",
      "Parameters": {
        "s3Uri.$": "$.s3Uri"
      },
      "ResultPath": "$.s3Data",
      "Next": "ProcessAllFiles",
      "Catch": [
        {
          "ErrorEquals": [
            "States.ALL"
          ],
          "ResultPath": "$.error",
          "Next": "MarkS3ReadFailed"
        }
      ]
    },
    "MarkS3ReadFailed": {
      "Type": "Task",
      "Resource": "arn:aws:lambda:ap-south-1:640168441407:function:YC-sfn-fail-lambda",
      "Parameters": {
        "status": "failed",
        "error.$": "$.error",
        "message": "Unable to read or parse S3 file",
        "s3Uri.$": "$.s3Uri"
      },
      "End": true
    },
    "ProcessAllFiles": {
      "Type": "Map",
      "ItemsPath": "$.s3Data.files",
      "MaxConcurrency": 5,
      "ResultPath": "$.results",
      "ItemProcessor": {
        "ProcessorConfig": {
          "Mode": "INLINE"
        },
        "StartAt": "FetchRequestedFields",
        "States": {
          "FetchRequestedFields": {
            "Type": "Task",
            "Resource": "arn:aws:lambda:ap-south-1:640168441407:function:YC-dev-sfn-fetch_requested_fields_lambda",
            "ResultPath": "$.fetchFieldsResult",
            "Next": "RunTextract",
            "Catch": [
              {
                "ErrorEquals": [
                  "States.ALL"
                ],
                "ResultPath": "$.error",
                "Next": "MarkFailed"
              }
            ]
          },
          "RunTextract": {
            "Type": "Task",
            "Resource": "arn:aws:lambda:ap-south-1:640168441407:function:YC-dev-sfn-run_textract",
            "Parameters": {
              "fields.$": "$.fetchFieldsResult.fields",
              "userId.$": "$.userId",
              "clusterId.$": "$.clusterId",
              "fileId.$": "$.fileId",
              "creditId.$": "$.creditId"
            },
            "ResultPath": "$.textractResult",
            "Next": "RunLLMExtraction",
            "Catch": [
              {
                "ErrorEquals": [
                  "States.ALL"
                ],
                "ResultPath": "$.error",
                "Next": "MarkFailed"
              }
            ]
          },
          "RunLLMExtraction": {
            "Type": "Task",
            "Resource": "arn:aws:lambda:ap-south-1:640168441407:function:YC-dev-sfn-extract_fields_llm",
            "Parameters": {
              "normalized_data.$": "$.textractResult.normalized_data",
              "fields.$": "$.fetchFieldsResult.fields",
              "userId.$": "$.userId",
              "clusterId.$": "$.clusterId",
              "fileId.$": "$.fileId",
              "creditId.$": "$.creditId",
              "page_count.$": "$.textractResult.page_count",
              "filename.$": "$.textractResult.filename"
            },
            "ResultPath": "$.llmResult",
            "End": true,
            "Catch": [
              {
                "ErrorEquals": [
                  "States.ALL"
                ],
                "ResultPath": "$.error",
                "Next": "MarkFailed"
              }
            ]
          },
          "MarkFailed": {
            "Type": "Task",
            "Resource": "arn:aws:lambda:ap-south-1:640168441407:function:YC-sfn-fail-lambda",
            "Parameters": {
              "status": "failed",
              "error.$": "$.error",
              "userId.$": "$.userId",
              "clusterId.$": "$.clusterId",
              "fileId.$": "$.fileId",
              "creditId.$": "$.creditId"
            },
            "End": true
          }
        }
      },
      "End": true
    }
  }
}