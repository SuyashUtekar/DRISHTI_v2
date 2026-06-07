import logging
from typing import Dict, Any, Literal

from langgraph.graph import StateGraph, END

from drishti.state import RBIState
from drishti.nodes.decomposition import decompose_and_paraphrase
from drishti.nodes.hierarchical_classifier import hierarchical_classifier
from drishti.nodes.planner import planner_agent
from drishti.nodes.executor import parallel_executor, join_results
from drishti.nodes.validator import validator_node
from drishti.nodes.synthesizer import synthesizer_agent
from drishti.nodes.audit import audit_logger
from drishti.nodes.error_handler import error_handler

from drishti.tools.sql_tool import execute_nl_sql
from drishti.tools.nosql_tool import execute_nl_nosql
from drishti.tools.vector_tool import execute_vector_search
from drishti.tools.viz_tool import generate_chart_spec

logger = logging.getLogger("drishti.graph")

# -------------------------------------------------------------
# 1. Individual Tool Node Wrappers for Single-Source Paths
# -------------------------------------------------------------
def sql_node(state: RBIState) -> Dict[str, Any]:
    logger.info("Executing single SQL tool node...")
    res = execute_nl_sql(state["query"], state["decomposition"], state["dept"])
    return {
        "sql_result": res,
        "error": res.get("error"),
        "audit_log": state["audit_log"] + [{"node": "nl_sql_tool", "status": "completed"}]
    }

def nosql_node(state: RBIState) -> Dict[str, Any]:
    logger.info("Executing single NoSQL tool node...")
    res = execute_nl_nosql(state["query"], state["decomposition"], state["dept"])
    return {
        "nosql_result": res,
        "error": res.get("error"),
        "audit_log": state["audit_log"] + [{"node": "nl_nosql_tool", "status": "completed"}]
    }

def vector_node(state: RBIState) -> Dict[str, Any]:
    logger.info("Executing single Vector tool node...")
    circ_ref = state["decomposition"].get("filters", {}).get("circular_ref")
    res = execute_vector_search(state["query"], state["paraphrases"], state["dept"], circ_ref)
    return {
        "vector_result": res,
        "error": res.get("error"),
        "audit_log": state["audit_log"] + [{"node": "vector_search_tool", "status": "completed"}]
    }

def viz_node(state: RBIState) -> Dict[str, Any]:
    logger.info("Executing visualization specs generator node...")
    # Generate charts from sql or nosql results
    rows = []
    sql_res = state.get("sql_result")
    nosql_res = state.get("nosql_result")
    
    if sql_res and sql_res.get("success") and sql_res.get("rows"):
        rows = sql_res["rows"]
    elif nosql_res and nosql_res.get("success") and nosql_res.get("docs"):
        rows = nosql_res["docs"]
        
    spec = generate_chart_spec(rows, state["query_type"])
    return {
        "viz_spec": spec,
        "audit_log": state["audit_log"] + [{"node": "viz_tool", "status": "completed"}]
    }

# -------------------------------------------------------------
# 2. Routing Logic Functions (Conditional Edges)
# -------------------------------------------------------------
def route_l1(state: RBIState) -> Literal["planner_agent", "error_handler"]:
    if state["is_valid"]:
        return "planner_agent"
    return "error_handler"

def route_sources(state: RBIState) -> Literal["nl_sql_tool", "nl_nosql_tool", "vector_search_tool", "parallel_executor"]:
    sources = state["sources"]
    if len(sources) > 1:
        return "parallel_executor"
    elif len(sources) == 1:
        source = sources[0]
        if source == "sql":
            return "nl_sql_tool"
        elif source == "nosql":
            return "nl_nosql_tool"
        elif source == "vector":
            return "vector_search_tool"
    # Default fallback
    return "vector_search_tool"

def route_validator(state: RBIState) -> Literal["error_handler", "viz_tool", "synthesizer_agent"]:
    status = state["validation_status"]
    if status == "FAIL":
        return "error_handler"
    
    # Check if query type is viz
    if state["query_type"] == "viz":
        return "viz_tool"
        
    return "synthesizer_agent"

# -------------------------------------------------------------
# 3. LangGraph Construction
# -------------------------------------------------------------
builder = StateGraph(RBIState)

# Add all nodes
builder.add_node("decompose_and_paraphrase", decompose_and_paraphrase)
builder.add_node("hierarchical_classifier", hierarchical_classifier)
builder.add_node("planner_agent", planner_agent)
builder.add_node("nl_sql_tool", sql_node)
builder.add_node("nl_nosql_tool", nosql_node)
builder.add_node("vector_search_tool", vector_node)
builder.add_node("parallel_executor", parallel_executor)
builder.add_node("join_results", join_results)
builder.add_node("validator_node", validator_node)
builder.add_node("viz_tool", viz_node)
builder.add_node("synthesizer_agent", synthesizer_agent)
builder.add_node("audit_logger", audit_logger)
builder.add_node("error_handler", error_handler)

# Set starting entry point
builder.set_entry_point("decompose_and_paraphrase")

# Normal edges
builder.add_edge("decompose_and_paraphrase", "hierarchical_classifier")

# Conditional L1/L2 check edge
builder.add_conditional_edges(
    "hierarchical_classifier",
    route_l1,
    {
        "planner_agent": "planner_agent",
        "error_handler": "error_handler"
    }
)

# Conditional source routing edge
builder.add_conditional_edges(
    "planner_agent",
    route_sources,
    {
        "nl_sql_tool": "nl_sql_tool",
        "nl_nosql_tool": "nl_nosql_tool",
        "vector_search_tool": "vector_search_tool",
        "parallel_executor": "parallel_executor"
    }
)

# Data fetching leaves connect to Validator
builder.add_edge("nl_sql_tool", "validator_node")
builder.add_edge("nl_nosql_tool", "validator_node")
builder.add_edge("vector_search_tool", "validator_node")

# Parallel branch merges to Join Results first
builder.add_edge("parallel_executor", "join_results")
builder.add_edge("join_results", "validator_node")

# Conditional validation routing edge
builder.add_conditional_edges(
    "validator_node",
    route_validator,
    {
        "error_handler": "error_handler",
        "viz_tool": "viz_tool",
        "synthesizer_agent": "synthesizer_agent"
    }
)

# Viz node goes to synthesizer
builder.add_edge("viz_tool", "synthesizer_agent")

# Final execution sequence leads to audit then ends
builder.add_edge("synthesizer_agent", "audit_logger")
builder.add_edge("audit_logger", END)
builder.add_edge("error_handler", END)

# Compile compiled graph
compiled_graph = builder.compile()
