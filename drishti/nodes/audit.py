import logging
import json
import re
from datetime import datetime
from typing import Dict, Any
from pathlib import Path
from drishti.state import RBIState

logger = logging.getLogger("drishti.nodes.audit")

def audit_logger(state: RBIState) -> Dict[str, Any]:
    """
    LangGraph node: Logs query transactions and pipeline executions asynchronously
    to an append-only jsonl audit log file.
    """
    audit_file = Path(__file__).resolve().parent.parent.parent / "drishti_audit_log.jsonl"
    logger.info(f"Logging execution to audit file: {audit_file}")
    
    # 1. Mask query if it contains PII (simple check)
    clean_query = state["query"]
    # Mask Aadhaar & PAN in audit log
    clean_query = re_mask_pii(clean_query)
    
    # 2. Compile audit entry
    entry = {
        "timestamp": datetime.now().isoformat(),
        "session_id": state["session_id"],
        "dept": state["dept"],
        "query": clean_query,
        "is_valid": state["is_valid"],
        "sources": state["sources"],
        "query_type": state["query_type"],
        "execution_plan": state["execution_plan"],
        "validation_status": state["validation_status"],
        "confidence": state["confidence"],
        "response_length": len(state["final_response"]) if state.get("final_response") else 0,
        "error": state.get("error")
    }
    
    # Append to file
    try:
        with open(audit_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception as e:
        logger.error(f"Failed to write audit log entry: {e}")
        
    return {
        "audit_log": state["audit_log"] + [{"node": "audit_logger", "status": "completed"}]
    }

def re_mask_pii(text: str) -> str:
    """
    Utility to mask sensitive numbers in audit logs.
    """
    # Mask 12 digit Aadhaar
    text = re.sub(r"\b\d{12}\b", "[AADHAAR_MASKED]", text)
    # Mask PAN
    text = re.sub(r"\b[A-Z]{5}\d{4}[A-Z]\b", "[PAN_MASKED]", text, flags=re.IGNORECASE)
    return text
