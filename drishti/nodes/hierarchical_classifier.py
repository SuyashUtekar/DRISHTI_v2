import logging
import re
import json
from typing import Dict, Any, List
from drishti.state import RBIState
from drishti.config import DEPT_ACCESS_REGISTRY
from drishti.utils.llm import call_gemini_json
from drishti.utils.cache import fingerprint_query, cache_manager

logger = logging.getLogger("drishti.nodes.classifier")

# Regex checks for L1
SQL_INJECTION_PATS = [
    r"\bUNION\b\s+\bSELECT\b",
    r"\bDROP\b\s+\bTABLE\b",
    r"\bDELETE\b\s+\bFROM\b",
    r"\bUPDATE\b\s+\w+\s+\bSET\b",
    r"\bINSERT\b\s+\bINTO\b",
    r"\bTRUNCATE\b\s+\bTABLE\b",
    r"\bALTER\b\s+\bTABLE\b",
    r"\bEXEC\b\s*\("
]

CREDENTIAL_PATS = [
    r"\bpassword\b", r"\bsecret\b", r"\bapi_key\b", r"\btoken\b", r"\bcredential\b"
]

XSS_PATS = [
    r"<script", r"javascript:", r"onerror=", r"onload="
]

DOMAIN_KEYWORDS = [
    "bank", "npa", "fraud", "loan", "penalty", "circular", "complaint", 
    "inspection", "camels", "rbi", "dpd", "sarfaesi", "upi", "kyc", "fmrs",
    "asset", "provisioning", "divergence", "compliance", "cooperative", 
    "defaulter", "audit", "violation"
]

def perform_l1_validation(query: str) -> (bool, str):
    """
    Validates query: returns (is_valid, reason)
    """
    # 1. Regex guards (SQLi, XSS, creds)
    for pat in SQL_INJECTION_PATS:
        if re.search(pat, query, re.IGNORECASE):
            return False, "Suspicious query pattern detected (SQL Injection guard)."
            
    for pat in CREDENTIAL_PATS:
        if re.search(pat, query, re.IGNORECASE):
            return False, "Access to credentials/secrets is prohibited."
            
    for pat in XSS_PATS:
        if re.search(pat, query, re.IGNORECASE):
            return False, "Suspicious script tags detected (XSS guard)."
            
    # 2. Structural checks
    if len(query) < 5:
        return False, "Query is too short. Please ask a complete question."
        
    if len(query) > 1000:
        return False, "Query exceeds length limit. Please make it concise."
        
    # 3. Domain keyword pre-check (returns valid if positive, otherwise LLM decides)
    clean_query = query.lower()
    if any(kw in clean_query for kw in DOMAIN_KEYWORDS):
        return True, ""
        
    # 4. LLM fallback check for edge cases
    prompt = f"""
    Is this query related to banking regulation, RBI supervision, non-performing assets, fraud, cooperative banks, payment metrics, or official policy directions?
    Query: "{query}"
    
    Answer in JSON format with keys: "is_valid" (boolean) and "reason" (string or null).
    """
    mock_l1 = {"is_valid": True, "reason": None}
    l1_json = call_gemini_json(
        prompt=prompt,
        system_instruction="You are an RBI Security Gateway auditor.",
        mock_data=mock_l1
    )
    
    is_valid = l1_json.get("is_valid", False)
    reason = l1_json.get("reason", "Out of banking supervision domain.") if not is_valid else None
    return is_valid, reason

def perform_l2_routing(query: str, decomposition: Dict[str, Any], dept: str) -> (List[str], str, float):
    """
    Routes query: returns (sources, query_type, confidence)
    """
    # 1. Routing Cache Check
    fingerprint = fingerprint_query(query)
    cache_key = f"route:{dept}:{fingerprint}"
    cached = cache_manager.get(cache_key)
    if cached:
        logger.info(f"L2 routing cache hit for query: {query}")
        return cached["sources"], cached["query_type"], cached["confidence"]

    # 2. Signal-based rule routing
    sources = []
    query_type = "lookup"
    confidence = 0.5
    
    clean_query = query.lower()
    
    # Check indicators
    sql_signals = ["npa", "penalty", "assets", "dpd", "inspections", "metrics", "failed_txn", "rtgs", "neft"]
    nosql_signals = ["complaints", "alerts", "returns", "submissions", "escalation", "delay_days"]
    vector_signals = ["circular", "document", "guideline", "direction", "master circular", "regulation", "says"]
    viz_signals = ["chart", "plot", "trend", "graph", "compare", "distribution", "month-wise", "visualize"]
    
    has_sql = any(s in clean_query for s in sql_signals) or any(k in decomposition.get("filters", {}) for k in ["bank_id", "dpd", "sector", "npa_category", "amount_cr"])
    has_nosql = any(s in clean_query for s in nosql_signals)
    has_vector = any(s in clean_query for s in vector_signals) or "circular_ref" in decomposition.get("filters", {})
    has_viz = any(s in clean_query for s in viz_signals)
    
    if has_sql: sources.append("sql")
    if has_nosql: sources.append("nosql")
    if has_vector: sources.append("vector")
    
    if len(sources) > 1:
        query_type = "multi_hop"
        confidence = 0.9
    elif has_viz:
        query_type = "viz"
        confidence = 0.8
    elif has_sql:
        query_type = "report"
        confidence = 0.85
    elif has_nosql:
        query_type = "report"
        confidence = 0.85
    elif has_vector:
        query_type = "lookup"
        confidence = 0.95
        
    # If no sources matched, or confidence is low, call LLM
    if not sources or confidence < 0.8:
        prompt = f"""
        Given the RBI banking supervision query: "{query}"
        And the extracted filters: {json.dumps(decomposition.get("filters", {}))}
        
        Classify:
        1. "sources": List of database sources needed to answer. Options: "sql" (structured DB like banks, NPAs, penalties), "nosql" (event docs like alerts, complaints, returns), "vector" (guidelines, PDFs, text descriptions).
        2. "query_type": Type of question. Options: "lookup" (simple search), "report" (aggregation/filter), "viz" (chart rendering required), "multi_hop" (requires joining SQL + NoSQL or SQL + Vector).
        3. "confidence": Float between 0.0 and 1.0.

        Return JSON format with keys: "sources" (list), "query_type" (string), "confidence" (float).
        """
        
        mock_l2 = {
            "sources": sources if sources else ["sql"],
            "query_type": query_type,
            "confidence": 0.9
        }
        
        l2_json = call_gemini_json(
            prompt=prompt,
            system_instruction="You are an RBI intent router routing queries to SQL, MongoDB, and Vector circular indexes.",
            mock_data=mock_l2
        )
        
        sources = l2_json.get("sources", ["sql"])
        query_type = l2_json.get("query_type", "report")
        confidence = l2_json.get("confidence", 0.7)

    # 3. Apply Department Access Control
    dept_rules = DEPT_ACCESS_REGISTRY.get(dept, DEPT_ACCESS_REGISTRY["DEPT_EXEC"])
    allowed_sources = dept_rules["allowed_sources"]
    
    # Filter sources based on department permissions
    final_sources = [s for s in sources if s in allowed_sources]
    if not final_sources and sources:
        # If user tried to access unauthorized sources, trigger permission warning
        raise PermissionError(f"Department '{dept}' is not authorized to access data sources: {sources}")
        
    # Cache result
    cache_manager.set(cache_key, {
        "sources": final_sources,
        "query_type": query_type,
        "confidence": confidence
    }, ex=300)
    
    return final_sources, query_type, confidence

def hierarchical_classifier(state: RBIState) -> Dict[str, Any]:
    """
    LangGraph node combining L1 validation and L2 intent routing.
    """
    query = state["query"]
    decomposition = state["decomposition"]
    dept = state["dept"]
    
    logger.info(f"Classifying intent for query: {query}")
    
    # 1. Level 1 Validation
    is_valid, invalid_reason = perform_l1_validation(query)
    
    # 2. Level 2 Routing (only if valid)
    sources = []
    query_type = "lookup"
    confidence = 0.0
    error = None
    
    if is_valid:
        try:
            sources, query_type, confidence = perform_l2_routing(query, decomposition, dept)
        except PermissionError as pe:
            is_valid = False
            invalid_reason = str(pe)
        except Exception as e:
            error = f"L2 routing exception: {e}"
            logger.error(error)
            
    # Return state updates
    return {
        "is_valid": is_valid,
        "invalid_reason": invalid_reason,
        "sources": sources,
        "query_type": query_type,
        "confidence": confidence,
        "error": error or state.get("error"),
        "audit_log": state["audit_log"] + [{"node": "hierarchical_classifier", "status": "completed"}]
    }
