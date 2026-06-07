import logging
import json
from typing import Dict, Any, List
from drishti.config import DEPT_ACCESS_REGISTRY
from drishti.utils.db_connections import mongodb_client
from drishti.utils.llm import call_gemini_json

logger = logging.getLogger("drishti.tools.nosql")

def enforce_nosql_guards(query_type: str, spec: Any, dept: str) -> (bool, str, Any):
    """
    Enforces MongoDB security constraints. Returns (is_safe, error_msg, modified_spec).
    """
    if query_type not in ["find", "aggregate"]:
        return False, "Security block: Only 'find' and 'aggregate' operations are allowed.", None
        
    # Check for forbidden fields/operators (like $out, $merge)
    spec_str = json.dumps(spec)
    blocked_operators = ["$out", "$merge"]
    for op in blocked_operators:
        if op in spec_str:
            return False, f"Security block: Forbidden aggregation stage '{op}' detected.", None
            
    # Apply department restrictions
    dept_rules = DEPT_ACCESS_REGISTRY.get(dept, DEPT_ACCESS_REGISTRY["DEPT_EXEC"])
    restricted_collections = dept_rules.get("restricted_collections", [])
    
    # Check if we are trying to access a restricted collection
    # In MongoDB, collection name is passed externally, so we check it in execution method.
    
    return True, "", spec

def execute_nl_nosql(query: str, decomposition: Dict[str, Any], dept: str) -> Dict[str, Any]:
    """
    Generates and executes MongoDB query based on user prompt.
    """
    # 1. Determine collection name
    # Fallback default collection
    col_name = "bank_complaints"
    clean_q = query.lower()
    if "alert" in clean_q or "supervisory" in clean_q:
        col_name = "supervisory_alerts"
    elif "return" in clean_q or "submission" in clean_q or "ret-" in clean_q:
        col_name = "bank_returns_submissions"

    # 2. Check department collection permission
    dept_rules = DEPT_ACCESS_REGISTRY.get(dept, DEPT_ACCESS_REGISTRY["DEPT_EXEC"])
    if col_name in dept_rules.get("restricted_collections", []):
        return {
            "success": False,
            "error": f"Department '{dept}' is not authorized to access collection '{col_name}'.",
            "docs": []
        }

    # 3. Generate MongoDB Query using LLM
    collection_schemas = {
        "bank_complaints": "{_id: string, bank_id: string, bank_name: string, complainant_type: string, complaint_category: string, complaint_subcategory: string, amount_disputed_lakh: number, complaint_date: string, status: string, escalation_level: number, rbi_intervention_required: boolean, resolution_deadline: string, complaint_text: string, prior_bank_response: string, city: string, tags: list}",
        "supervisory_alerts": "{_id: string, alert_type: string, severity: string, bank_id: string, bank_name: string, triggered_on: string, trigger_metric: string, trigger_value: number, threshold: number, recommended_action: string, assigned_dept: string, status: string, auto_escalate_by: string, supporting_data: {prev_quarter_npa_pct: number, qoq_change_pct: number, top_defaulting_sectors: list}}",
        "bank_returns_submissions": "{_id: string, bank_id: string, bank_name: string, return_type: string, return_description: string, period: string, due_date: string, submitted_date: string, submission_delay_days: number, status: string, penalty_applicable: boolean, data_quality_score: number, remarks: string}"
    }

    schema = collection_schemas[col_name]
    prompt = f"""
    You are a MongoDB analyst for the Reserve Bank of India.
    Write a MongoDB query for collection '{col_name}' matching schema:
    {schema}
    
    Query specifications:
    - Return ONLY valid JSON format.
    - Choose "operation": "find" or "aggregate".
    - Choose "spec": The query filter dict (for find) or pipeline list (for aggregate).
    
    User Query: "{query}"
    Extracted filters: {json.dumps(decomposition.get("filters", {}))}
    
    Return JSON format:
    {{
       "operation": "find" | "aggregate",
       "spec": <dict_or_list>
    }}
    """
    
    mock_spec = {
        "operation": "find",
        "spec": {"bank_id": decomposition.get("filters", {}).get("bank_id", "BNK002")}
    }
    
    if "complain" in clean_q or "dispute" in clean_q:
        mock_spec = {
            "operation": "find",
            "spec": {"status": "OPEN"}
        }
    elif "alert" in clean_q:
        mock_spec = {
            "operation": "find",
            "spec": {"severity": "HIGH"}
        }
        
    query_json = call_gemini_json(
        prompt=prompt,
        system_instruction="Generate only MongoDB find/aggregate specifications in structured JSON.",
        mock_data=mock_spec
    )
    
    op = query_json.get("operation", "find")
    spec = query_json.get("spec", {})
    
    # 4. Enforce Guards
    is_safe, error_msg, modified_spec = enforce_nosql_guards(op, spec, dept)
    if not is_safe:
        return {
            "success": False,
            "error": error_msg,
            "docs": []
        }
        
    try:
        collection = mongodb_client.get_collection("rbi_supervision_db", col_name)
        if op == "find":
            # Apply limit 200
            docs = collection.find(modified_spec)
            # Handle mock collection returning list directly vs PyMongo cursor
            if not isinstance(docs, list):
                docs = list(docs.limit(200))
            else:
                docs = docs[:200]
        else:
            # Aggregate stage limits
            pipeline = modified_spec
            # Append limit stage if not present
            if not any("$limit" in stage for stage in pipeline):
                pipeline.append({"$limit": 200})
            docs = collection.aggregate(pipeline)
            if not isinstance(docs, list):
                docs = list(docs)
                
        # Stringify object IDs if any
        for doc in docs:
            if "_id" in doc and not isinstance(doc["_id"], str):
                doc["_id"] = str(doc["_id"])
                
        return {
            "success": True,
            "collection": col_name,
            "operation": op,
            "spec": modified_spec,
            "docs": docs,
            "doc_count": len(docs),
            "error": None
        }
    except Exception as e:
        logger.error(f"MongoDB query execution failed: {e}")
        return {
            "success": False,
            "error": f"Database execution error: {e}",
            "docs": []
        }
