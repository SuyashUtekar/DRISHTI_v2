import logging
from typing import Dict, Any
from drishti.state import RBIState

logger = logging.getLogger("drishti.nodes.error")

def error_handler(state: RBIState) -> Dict[str, Any]:
    """
    LangGraph node: Handles rejections and execution errors gracefully,
    suppressing server stack traces and showing clean regulatory guidance.
    """
    logger.warning("Error handler triggered.")
    
    # 1. Check if L1 rejected it
    is_valid = state.get("is_valid", True)
    invalid_reason = state.get("invalid_reason")
    error = state.get("error")
    
    response = ""
    
    if not is_valid:
        response = f"""### ❌ Request Denied (Security & Scope Gate)
        
Your query was rejected by the DRISHTI input validation layer.
* **Reason**: {invalid_reason or "Suspicious query format or out-of-scope query."}
* **Guidance**: Regulated users are only allowed to query historical banking data, regulatory returns, circular directions, or supervisory metrics. Any queries containing SQL keywords like `DROP`/`DELETE`, script tags, or non-banking topics are blocked automatically.
"""
    elif error:
        response = f"""### ⚠️ Pipeline Execution Warning
        
An error occurred during the execution of your query trace.
* **Details**: {error}
* **Guidance**: Please verify that the local fallback database `drishti_fallback.db` is present in the DRISHTI folder or that PostgreSQL/MongoDB servers are active.
"""
    else:
        response = "### ⚠️ Unknown System State\n\nAn unexpected pipeline transition has occurred. Please check system audit logs."
        
    return {
        "final_response": response,
        "validation_status": "FAIL" if not is_valid else "ERROR",
        "confidence": 0.0,
        "audit_log": state["audit_log"] + [{"node": "error_handler", "status": "completed"}]
    }
