import logging
import re
import json
from datetime import datetime
from typing import Dict, Any, List
from drishti.state import RBIState
from drishti.utils.llm import call_gemini_json

logger = logging.getLogger("drishti.nodes.validator")

# Regex patterns for sensitive PII
AADHAAR_PAT = re.compile(r"\b\d{12}\b")
PAN_PAT = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]{1}\b", re.IGNORECASE)

def scan_pii(data_str: str) -> bool:
    """
    Scans serialized string for Aadhaar or PAN leaks.
    """
    if AADHAAR_PAT.search(data_str):
        return True
    if PAN_PAT.search(data_str):
        return True
    return False

def validator_node(state: RBIState) -> Dict[str, Any]:
    """
    LangGraph node: Quality gate implementing rule-first checks and LLM-fallback audits.
    """
    logger.info("Running quality validation node...")
    sql_res = state.get("sql_result")
    nosql_res = state.get("nosql_result")
    vector_res = state.get("vector_result")
    joined_res = state.get("joined_result")
    
    validation_status = "PASS"
    confidence = 0.95
    reasons = []
    
    # 1. Gather all result datasets
    datasets = []
    if sql_res and sql_res.get("success"):
        datasets.extend(sql_res.get("rows", []))
    if nosql_res and nosql_res.get("success"):
        datasets.extend(nosql_res.get("docs", []))
        
    # Handle joined result
    if joined_res:
        if isinstance(joined_res, list):
            datasets.extend(joined_res)
        elif isinstance(joined_res, dict):
            for v in joined_res.values():
                if isinstance(v, list):
                    datasets.extend(v)

    # Rule 1: Empty dataset check
    if not datasets and (not vector_res or not vector_res.get("chunks")):
        validation_status = "LOW_CONF"
        confidence = 0.3
        reasons.append("No database rows or document chunks returned for query.")
        
    # Rule 2: Amount boundaries sanity check
    # Check that outstanding/sanctioned/penalty amounts are positive and within rational limits (< 10 Lakh Cr)
    for row in datasets:
        for k, v in row.items():
            if "amt" in k.lower() or "amount" in k.lower() or "outstanding" in k.lower():
                try:
                    val = float(v) if v is not None else 0.0
                    if val < 0:
                        validation_status = "FAIL"
                        confidence = 0.1
                        reasons.append(f"Negative amount detected: {k} = {val}")
                    elif val > 1000000.0:  # 10 Lakh Cr limit
                        validation_status = "FAIL"
                        confidence = 0.1
                        reasons.append(f"Improbably large transaction amount: {k} = {val} Cr")
                except ValueError:
                    pass

    # Rule 3: Date range sanity check (no future dates for historical logs)
    current_year = datetime.now().year
    for row in datasets:
        for k, v in row.items():
            if "date" in k.lower() or "registered_on" in k.lower() or "classification_date" in k.lower():
                if isinstance(v, str) and re.match(r"\d{4}-\d{2}-\d{2}", v):
                    try:
                        year = int(v.split("-")[0])
                        if year > current_year:
                            validation_status = "LOW_CONF"
                            confidence = 0.5
                            reasons.append(f"Future date detected in historical field: {k} = {v}")
                    except ValueError:
                        pass

    # Rule 4: PII leakage check (Aadhaar, PAN scan)
    serialized_data = json.dumps(datasets)
    if scan_pii(serialized_data):
        validation_status = "FAIL"
        confidence = 0.0
        reasons.append("Security Block: Potential PII leakage (Aadhaar/PAN pattern found in results).")

    # 2. LLM validation fallback on anomalies
    if validation_status in ["FAIL", "LOW_CONF"] and confidence > 0.0:
        # Call LLM to audit if it's a false positive or actual failure
        prompt = f"""
        Audit the following warning flags triggered by database values:
        Flags: {", ".join(reasons)}
        Data snippet: {serialized_data[:800]}
        
        Is this data corrupted, unsafe, or can it be safely released to supervisor?
        Return JSON with:
        - "override_status": "PASS" or "FAIL"
        - "revised_confidence": float (0.0 to 1.0)
        - "audit_comment": string
        """
        mock_audit = {
            "override_status": "FAIL",
            "revised_confidence": 0.2,
            "audit_comment": "Rejecting query output due to validation failure."
        }
        audit_json = call_gemini_json(
            prompt=prompt,
            system_instruction="You are an RBI Database Integrity Validator.",
            mock_data=mock_audit
        )
        
        validation_status = audit_json.get("override_status", validation_status)
        confidence = audit_json.get("revised_confidence", confidence)
        logger.warning(f"LLM Validator override: {audit_json.get('audit_comment')}")

    logger.info(f"Validation finished: Status={validation_status}, Confidence={confidence}")
    return {
        "validation_status": validation_status,
        "confidence": confidence,
        "error": state.get("error") if validation_status == "PASS" else f"Validation Alert: {'; '.join(reasons)}",
        "audit_log": state["audit_log"] + [{"node": "validator_node", "status": f"completed_{validation_status.lower()}"}]
    }
