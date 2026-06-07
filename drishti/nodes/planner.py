import logging
from typing import Dict, Any, List
from drishti.state import RBIState
from drishti.utils.llm import call_gemini_json
from drishti.utils.cache import cache_manager

logger = logging.getLogger("drishti.nodes.planner")

def get_rule_based_plan(sources: List[str], query_type: str) -> List[str]:
    """
    Returns a deterministic execution plan based on sources and query type.
    """
    plan = []
    
    # 1. Determine execution/fetching nodes
    if len(sources) > 1:
        # Multi-source requires parallel execution and joining
        plan.extend(["parallel_executor", "join_results"])
    elif len(sources) == 1:
        source = sources[0]
        if source == "sql":
            plan.append("nl_sql_tool")
        elif source == "nosql":
            plan.append("nl_nosql_tool")
        elif source == "vector":
            plan.append("vector_search_tool")
            
    # 2. Append validation node
    if plan:
        plan.append("validator_node")
        
    # 3. Append visualization node if requested
    if query_type == "viz":
        plan.append("viz_tool")
        
    # 4. Append synthesizer for final text streaming
    plan.append("synthesizer_agent")
    
    return plan

def planner_agent(state: RBIState) -> Dict[str, Any]:
    """
    LangGraph node: Compiles the list of tools/nodes to execute.
    """
    sources = state["sources"]
    query_type = state["query_type"]
    query = state["query"]
    
    logger.info(f"Planning execution for sources: {sources}, query_type: {query_type}")
    
    # Check plan cache
    plan_hash = f"plan:{','.join(sorted(sources))}:{query_type}"
    cached_plan = cache_manager.get(plan_hash)
    if cached_plan:
        logger.info(f"Plan cache hit: {cached_plan}")
        return {
            "execution_plan": cached_plan,
            "audit_log": state["audit_log"] + [{"node": "planner_agent", "status": "completed"}]
        }
        
    # Compile plan (rule-based with LLM fallback if needed)
    execution_plan = get_rule_based_plan(sources, query_type)
    
    if not execution_plan:
        # LLM fallback for novel planning
        prompt = f"""
        Given the query sources: {sources}
        And the query type: {query_type}
        
        Define the ordered sequence of system nodes that must execute to answer this.
        Available nodes: "nl_sql_tool", "nl_nosql_tool", "vector_search_tool", "parallel_executor", "join_results", "validator_node", "viz_tool", "synthesizer_agent".
        
        Return JSON format with key: "execution_plan" (list of strings).
        """
        mock_plan = {"execution_plan": ["nl_sql_tool", "validator_node", "synthesizer_agent"]}
        plan_json = call_gemini_json(
            prompt=prompt,
            system_instruction="You are an expert RBI supervisory workflow planner.",
            mock_data=mock_plan
        )
        execution_plan = plan_json.get("execution_plan", ["nl_sql_tool", "validator_node", "synthesizer_agent"])
        
    # Store in cache
    cache_manager.set(plan_hash, execution_plan, ex=600)
    
    return {
        "execution_plan": execution_plan,
        "audit_log": state["audit_log"] + [{"node": "planner_agent", "status": "completed"}]
    }
