from typing import TypedDict, List, Dict, Any, Optional

class RBIState(TypedDict):
    query: str
    dept: str
    session_id: str
    is_valid: bool
    invalid_reason: Optional[str]
    decomposition: Dict[str, Any]  # entities, filters, sub-queries
    paraphrases: List[str]          # formal + keyword dense versions
    sources: List[str]              # ['sql', 'nosql', 'vector']
    query_type: str                 # report, lookup, viz, multi_hop
    execution_plan: List[str]       # ordered tool execution plan
    sql_result: Optional[Any]
    nosql_result: Optional[Any]
    vector_result: Optional[Any]
    joined_result: Optional[Any]
    validation_status: str          # PASS, FAIL, LOW_CONF
    confidence: float               # 0.0 to 1.0
    viz_spec: Optional[Dict[str, Any]] # Chart.js spec JSON
    final_response: str             # synthesized streamed response
    audit_log: List[Dict[str, Any]] # trace log of execution
    error: Optional[str]            # error messages if any
