### app.py

# app.py
import os
import json
import traceback
from dotenv import load_dotenv
from uuid import uuid4
import time
from typing import List, Dict
import re
# --- Load environment variables ---
load_dotenv()





# --- Service imports ---
from mongo import (
    fetch_requested_fields,
    fetch_extracted_text,
    mark_file_as_failed,
    extract_field_values_with_llm_forfields,
    update_job_status,
    get_mongo_collection,
    delete_credit_record,
    extract_table_fields_with_llm,
    update_extraction_results_to_mongo
)
from config import S3_BUCKET_NAME


import re


def split_pages_from_normalized_data(normalized_data: str):
    """
    Split structured text into logical pages using 📝 Page X of Y markers as boundaries.
    """
    if not normalized_data:
        return {}

    text = normalized_data.encode('utf-8', 'ignore').decode('utf-8')
    pages = re.split(r"📝\s*Page\s*\d+\s*of\s*\d+", text)

    page_dict = {}
    for i, content in enumerate(pages, start=1):
        clean = content.strip()
        if clean:
            page_dict[f"Page {i}"] = clean

    print(f"📄 Split structured text into {len(page_dict)} pages.")
    return page_dict


def process_each_page_with_llm(structured_tables: str, fields, agent):
    """
    Process each page of structured data with the LLM.
    ✅ Automatically merges all table names and appends rows under the correct keys.
    ✅ Works for any table names (e.g., SKU#, Order Info, Totals, etc.)
    """
    page_dict = split_pages_from_normalized_data(structured_tables)
    combined_result = {}

    for page_name, page_text in page_dict.items():
        print(f"\n🔹 Sending {page_name} to LLM...")

        try:
            llm_result = extract_table_fields_with_llm(page_text, fields, agent)
            print(f"✅ {page_name} extraction result →", llm_result)

            if isinstance(llm_result, dict):
                # Merge all tables dynamically
                for table_name, rows in llm_result.items():
                    if not rows:
                        continue

                    # Initialize if missing
                    if table_name not in combined_result:
                        combined_result[table_name] = []

                    # Extend rows
                    if isinstance(rows, list):
                        combined_result[table_name].extend(rows)
                    else:
                        print(f"⚠️ {page_name} → Unexpected format for {table_name}: {type(rows)}")

            elif isinstance(llm_result, list):
                # If no table name (rare case), merge into a generic list
                combined_result.setdefault("Unnamed Table", []).extend(llm_result)

            else:
                print(f"⚠️ {page_name} → Ignored result of type {type(llm_result)}")

        except Exception as e:
            print(f"❌ Error processing {page_name}: {e}")
            traceback.print_exc()

          # ✅ Add short delay to prevent API overlap or context exhaustion
        print(f"⏳ Sleeping {1.5} seconds before next page...")
        time.sleep(1.5)

    print("\n✅ Final combined output (merged by table name):")
    for k, v in combined_result.items():
        print(f"   {k}: {len(v)} rows")

    return combined_result


# -----------------------------
# Helper Functions
# -----------------------------

def extract_structure_tables(text: str):
    """
    Extract all tables (📊 **Table X:**) from markdown-like text chunks.

    Returns a list of dicts:
    [
        {
            "chunk_page": 1,
            "table_name": "Table 1",
            "table_content": "Order Date | Ship Date | ..."
        },
        ...
    ]
    """

    structure_table = []
    # Split the full text into chunks by marker
    chunks = re.split(r"📝 =====  CHUNKR PAGE NUMBER (\d+) =====", text)

    # chunks structure → ['', '1', '...page1text...', '2', '...page2text...']
    for i in range(1, len(chunks), 2):
        page_number = chunks[i]
        page_text = chunks[i + 1]

        # Find all tables inside this page
        table_pattern = re.compile(
            r"(📊 \*\*(Table\s*\d+):\*\*\s*\n([\s\S]*?))(?=(?:📊 \*\*Table|\Z))"
        )
        for match in table_pattern.finditer(page_text.strip()):
            full_table_text = match.group(1).strip()
            table_name = match.group(2).strip()
            table_body = match.group(3).strip()

            structure_table.append({
                "chunk_page": int(page_number),
                "table_name": table_name,
                "table_content": table_body
            })

    return structure_table



def combine_structured_tables(structured_tables: list[dict]) -> str:
    """
    Combine all structured table contents into formatted markdown-style text.

    Example output:
    📊 **Table 1:**
    Number | Description | U.O.M | Count
    :----- | :---------- | :---- | :----
    ...
    📊 **Table 2:**
    ...
    """
    combined_text = ""

    for table in structured_tables:
        table_name = table.get("table_name", "Table")
        table_content = table.get("table_content", "").strip()

        if not table_content:
            continue

        # Normalize multiple newlines and trim trailing spaces
        table_content = "\n".join([line.rstrip() for line in table_content.splitlines() if line.strip()])

        # Add formatted markdown heading and table content
        combined_text += f"📊 **{table_name}:**\n{table_content}\n\n"

    return combined_text.strip()


def format_normalized_data(data: dict) -> str:
    """
    Takes a dict containing 'normalized_data' (as a single string with \n) 
    and returns a clean, properly formatted text block with newlines restored.
    
    Example input:
      {'page_count': 1, 'normalized_data': '===== CHUNKR PAGE NUMBER 1 =====\\nFB - Beverage ...'}
    
    Example output:
      ===== CHUNKR PAGE NUMBER 1 =====
      FB - Beverage Inventory
      ...
    """
    if not data or "normalized_data" not in data:
        return ""

    # Extract the raw text
    text = data.get("normalized_data", "")
    
    # Ensure any escaped newlines become real newlines
    # formatted_text = text.encode('utf-8').decode('unicode_escape')
    
    # Optional cleanup: remove accidental double newlines or trailing spaces
    lines = [line.rstrip() for line in text.splitlines()]
    text = "\n".join(lines).strip()
    
    return text

def normalize_textract_output(text: str) -> Dict[str, List[str]]:
    """
    Splits a Textract OCR text into structured segments:
    - paragraphs (normal text)
    - tables (pipe-delimited)
    Returns them in order, preserving structure and content.
    """
    lines = [ln.rstrip() for ln in text.splitlines()]
    blocks = []
    current_block = []
    current_type = None

    def push_block():
        if current_block:
            blocks.append({
                "type": current_type or "paragraph",
                "content": "\n".join(current_block).strip()
            })

    for line in lines:
        if not line.strip():
            # blank line separates blocks
            push_block()
            current_block, current_type = [], None
            continue

        # detect pipe table line
        if re.search(r'\|', line):
            if current_type != "table":
                push_block()
                current_type = "table"
                current_block = [line]
            else:
                current_block.append(line)
        else:
            # normal paragraph or title
            if current_type != "paragraph":
                push_block()
                current_type = "paragraph"
                current_block = [line]
            else:
                current_block.append(line)

    push_block()
    return blocks


def format_table_block(block_text: str) -> str:
    """
    Formats Markdown-style tables into a clean aligned layout.
    """
    lines = [ln.strip() for ln in block_text.splitlines() if ln.strip()]
    if not lines:
        return ""

    # split into cells
    rows = [re.split(r'\s*\|\s*', ln.strip('|')) for ln in lines]
    # remove markdown header separators like --- | ---
    rows = [r for r in rows if not all(re.match(r'^-+$', c) for c in r if c)]

    # compute max width per column
    col_widths = [max(len(c) for c in col) for col in zip(*rows)]
    formatted_rows = []
    for row in rows:
        formatted_rows.append(" | ".join(c.ljust(col_widths[i]) for i, c in enumerate(row)))

    return "\n".join(formatted_rows)


def structure_textract_text(raw_text: str) -> str:
    """
    Creates a readable unified text from Textract OCR,
    formatting paragraphs and tables properly.
    """
    blocks = normalize_textract_output(raw_text)
    formatted_parts = []
    table_counter = 0

    for blk in blocks:
        if blk["type"] == "table":
            table_counter += 1
            formatted_parts.append(f"\n📊 **Table {table_counter}:**\n{format_table_block(blk['content'])}")
        else:
            formatted_parts.append(f"\n📝 {blk['content']}")

    return "\n".join(formatted_parts)


def split_lines_and_tables(text: str):
    """
    Splits a formatted document into two lists:
      - lines: all '📝' text content
      - tables: all '📊' table content (structured as Markdown-style text)

    Args:
        text (str): full document text

    Returns:
        tuple: (lines, tables)
    """
    lines = []
    tables = []
    current_table = []
    in_table = False

    for raw_line in text.splitlines():
        line = raw_line.strip()

        if not line:
            continue

        # Detect start of a new table block
        if line.startswith("📊"):
            in_table = True
            current_table = []  # start fresh for this table
            continue

        # If currently reading a table
        if in_table:
            # Detect next section start (📝) → end of table
            if line.startswith("📝") or line.startswith("📊 **Table") or re.match(r"^📝|\Z", line):
                if current_table:
                    tables.append("\n".join(current_table))
                    current_table = []
                in_table = False
                # If it's a 📝 line, also treat it as text
                if line.startswith("📝"):
                    lines.append(line.replace("📝", "").strip())
            else:
                current_table.append(line)
            continue

        # Normal text (📝)
        if line.startswith("📝"):
            lines.append(line.replace("📝", "").strip())
        else:
            # Non-marked but still valid content (e.g., first few lines)
            lines.append(line)

    # If file ends with a table
    if current_table:
        tables.append("\n".join(current_table))

    return lines, tables

def split_fields_by_type(fields: list[dict]):
    """
    Splits the given list into two lists (or None if empty):
      - field_fields: all with fieldType == 'field'
      - table_fields: all with fieldType == 'table'

    Example:
        Input:
        [
            {'fieldType': 'table', 'tableName': 'SKU#', 'fieldName': 'Number', ...},
            {'fieldType': 'table', 'tableName': 'SKU#', 'fieldName': 'Count', ...}
        ]

        Output:
            field_fields = None
            table_fields = [
                {...}, {...}
            ]
    """
    field_fields = [f for f in fields if f.get("fieldType") == "field"]
    table_fields = [f for f in fields if f.get("fieldType") == "table"]

    # Convert empty lists to None
    field_fields = field_fields if field_fields else None
    table_fields = table_fields if table_fields else None

    return field_fields, table_fields



