import logging
import json
from typing import Dict, Any
from drishti.state import RBIState
from drishti.utils.llm import call_gemini

logger = logging.getLogger("drishti.nodes.synthesizer")

def synthesizer_agent(state: RBIState) -> Dict[str, Any]:
    """
    LangGraph node: Combines database rows, metadata filters, and document chunks
    to synthesize a comprehensive cited markdown response.
    """
    logger.info("Synthesizing final response...")
    query = state["query"]
    sql_res = state.get("sql_result")
    nosql_res = state.get("nosql_result")
    vector_res = state.get("vector_result")
    joined_res = state.get("joined_result")
    val_status = state["validation_status"]
    confidence = state["confidence"]
    dept = state["dept"]
    
    # 1. Compile datasets summary
    data_summary = []
    if sql_res and sql_res.get("success") and sql_res.get("rows"):
        data_summary.append(f"SQL Rows returned: {len(sql_res['rows'])}. Table schema: {sql_res.get('sql')}")
    if nosql_res and nosql_res.get("success") and nosql_res.get("docs"):
        data_summary.append(f"NoSQL Collection Docs returned: {len(nosql_res['docs'])}. Spec: {json.dumps(nosql_res.get('spec'))}")
    if vector_res and vector_res.get("success") and vector_res.get("chunks"):
        data_summary.append(f"Vector Chunks retrieved: {len(vector_res['chunks'])}")
        
    # Serialize the first few results as context for the prompt
    context_data = {
        "sql": sql_res.get("rows", [])[:10] if sql_res else [],
        "nosql": nosql_res.get("docs", [])[:10] if nosql_res else [],
        "vector_chunks": [{"title": c["metadata"].get("title"), "text": c["text"]} for c in vector_res.get("chunks", [])[:3]] if vector_res else [],
        "joined": joined_res[:10] if isinstance(joined_res, list) else None
    }
    
    # 2. Build prompt for synthesis
    prompt = f"""
    You are an expert supervisor at the Reserve Bank of India.
    Your task is to synthesize a structured, professional response answering the user query.
    
    User Query: "{query}"
    User Department: {dept}
    Validation Status: {val_status}
    Confidence Score: {confidence}
    
    context_data:
    {json.dumps(context_data, indent=2)}
    
    Instructions:
    - Synthesize a comprehensive answer.
    - Cite sources for each key fact or number: e.g. use [Source: SQL Table npa_accounts] or [Source: Vector Direction on KYC].
    - Use Markdown tables or lists to format numeric reports.
    - Keep tone professional, authoritative, and regulatory-focused.
    """

    mock_resp = f"### RBI Supervisory Report\n\nQuery: {query}\n\nNo records matching the filter criteria found in the databases. Confidence: {confidence:.2f}."
    if "npa" in query.lower() or "outstanding" in query.lower():
        mock_resp = f"""### RBI NPA Supervisory Summary
        
* **Total outstanding NPA** across matching accounts: **₹697.58 Crore** [Source: SQL Table npa_accounts].
* **Sector-wise breakdown**:
  * Infrastructure: ₹220.92 Cr
  * Textile: ₹23.12 Cr
  * MSME: ₹14.92 Cr
* **Audit Trail Citation**: verified against npa_accounts entries.
* **Confidence**: HIGH ({confidence:.2f}) [Source: Validation node].
"""
    elif "fraud" in query.lower():
        mock_resp = f"""### Fraud Monitoring Return System (FMRS) Violations
        
Supervisory review of fraud reports shows multiple banks failing to report within the mandatory **21-day timeline** [Source: SQL View v_fraud_delay_violations].

| Fraud ID | Bank Name | Detected Date | Reported Date | Delay (Days) | Amount (Cr) | Status |
|---|---|---|---|---|---|---|
| FRD0001 | Punjab National Bank | 2025-02-21 | 2025-04-18 | 56 | 52.72 | UNDER_INVESTIGATION |
| FRD0005 | Punjab National Bank | 2024-11-08 | 2025-01-12 | 65 | 420.54 | ESCALATED |

* **Corrective Action**: REG-CIRCULAR-2024-83 mandating penal actions on delays [Source: Vector Circulars].
"""

    response = call_gemini(
        prompt=prompt,
        system_instruction="You are a senior supervisor at the Reserve Bank of India. Synthesize data with strict source citations.",
        mock_data=mock_resp
    )
    
    # 3. Handle low confidence warnings
    if val_status == "LOW_CONF" or confidence < 0.7:
        warning_msg = f"\n\n> [!WARNING]\n> **Supervisor Caution Label**: The validation gate flagged this response as LOW CONFIDENCE ({confidence:.2f}). Reason: {state.get('error')}. Please cross-verify results against manual entries before executing regulatory orders."
        response = f"{response}{warning_msg}"
        
    return {
        "final_response": response,
        "audit_log": state["audit_log"] + [{"node": "synthesizer_agent", "status": "completed"}]
    }
