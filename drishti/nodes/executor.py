import logging
import asyncio
from typing import Dict, Any, List
from drishti.state import RBIState
from drishti.tools.sql_tool import execute_nl_sql
from drishti.tools.nosql_tool import execute_nl_nosql
from drishti.tools.vector_tool import execute_vector_search

logger = logging.getLogger("drishti.nodes.executor")

async def run_sql_async(query: str, decomposition: Dict[str, Any], dept: str) -> Dict[str, Any]:
    return await asyncio.to_thread(execute_nl_sql, query, decomposition, dept)

async def run_nosql_async(query: str, decomposition: Dict[str, Any], dept: str) -> Dict[str, Any]:
    return await asyncio.to_thread(execute_nl_nosql, query, decomposition, dept)

async def run_vector_async(query: str, paraphrases: List[str], dept: str, circular_ref: str = None) -> Dict[str, Any]:
    return await asyncio.to_thread(execute_vector_search, query, paraphrases, dept, circular_ref)

async def parallel_executor(state: RBIState) -> Dict[str, Any]:
    """
    LangGraph node: Runs multiple tools concurrently using asyncio.gather.
    """
    sources = state["sources"]
    query = state["query"]
    decomposition = state["decomposition"]
    paraphrases = state["paraphrases"]
    dept = state["dept"]
    
    logger.info(f"Running parallel executor for sources: {sources}")
    
    tasks = []
    task_keys = []
    
    if "sql" in sources:
        tasks.append(run_sql_async(query, decomposition, dept))
        task_keys.append("sql_result")
        
    if "nosql" in sources:
        tasks.append(run_nosql_async(query, decomposition, dept))
        task_keys.append("nosql_result")
        
    if "vector" in sources:
        circ_ref = decomposition.get("filters", {}).get("circular_ref")
        tasks.append(run_vector_async(query, paraphrases, dept, circ_ref))
        task_keys.append("vector_result")
        
    # Execute concurrently
    results = await asyncio.gather(*tasks, return_exceptions=True)
    
    state_updates = {}
    for key, res in zip(task_keys, results):
        if isinstance(res, Exception):
            logger.error(f"Async task {key} failed: {res}")
            state_updates[key] = {"success": False, "error": str(res)}
            state_updates["error"] = str(res)
        else:
            state_updates[key] = res
            
    # Add audit trace
    state_updates["audit_log"] = state["audit_log"] + [{"node": "parallel_executor", "status": "completed"}]
    return state_updates

def join_results(state: RBIState) -> Dict[str, Any]:
    """
    LangGraph node: Merges SQL, NoSQL, and Vector results in-memory on common join keys (bank_id or account_id).
    """
    logger.info("Joining execution results in-memory...")
    sql_res = state.get("sql_result")
    nosql_res = state.get("nosql_result")
    vector_res = state.get("vector_result")
    
    joined_data = []
    
    # 1. Join SQL + NoSQL (on bank_id or account_id)
    if sql_res and sql_res.get("success") and nosql_res and nosql_res.get("success"):
        sql_rows = sql_res.get("rows", [])
        nosql_docs = nosql_res.get("docs", [])
        
        # Check matching columns/keys
        for row in sql_rows:
            row_bank_id = row.get("bank_id")
            row_acc_id = row.get("account_id")
            
            for doc in nosql_docs:
                doc_bank_id = doc.get("bank_id")
                doc_acc_id = doc.get("account_id")
                
                # Check for bank_id overlap or account_id overlap
                if (row_bank_id and doc_bank_id and row_bank_id == doc_bank_id) or \
                   (row_acc_id and doc_acc_id and row_acc_id == doc_acc_id):
                    # Merge dictionaries with source prefixes
                    merged = {}
                    for k, v in row.items():
                        merged[f"sql_{k}"] = v
                    for k, v in doc.items():
                        merged[f"nosql_{k}"] = v
                    # Keep main join keys clean
                    merged["bank_id"] = row_bank_id or doc_bank_id
                    if row_acc_id or doc_acc_id:
                        merged["account_id"] = row_acc_id or doc_acc_id
                    joined_data.append(merged)
                    
    # 2. Join SQL + Vector
    elif sql_res and sql_res.get("success") and vector_res and vector_res.get("success"):
        sql_rows = sql_res.get("rows", [])
        chunks = vector_res.get("chunks", [])
        # Append related document text as context columns
        for row in sql_rows:
            row_bank_id = row.get("bank_id")
            for chunk in chunks:
                chunk_bank_id = chunk["metadata"].get("bank_id")
                if row_bank_id and chunk_bank_id and row_bank_id == chunk_bank_id:
                    merged = {f"sql_{k}": v for k, v in row.items()}
                    merged["vector_chunk"] = chunk["text"]
                    merged["vector_score"] = chunk["score"]
                    merged["bank_id"] = row_bank_id
                    joined_data.append(merged)

    # 3. Simple list merge if no keys intersected
    if not joined_data:
        # Fallback combination
        joined_data = {
            "sql": sql_res.get("rows", []) if sql_res else [],
            "nosql": nosql_res.get("docs", []) if nosql_res else [],
            "vector": vector_res.get("chunks", []) if vector_res else []
        }
        
    return {
        "joined_result": joined_data,
        "audit_log": state["audit_log"] + [{"node": "join_results", "status": "completed"}]
    }
