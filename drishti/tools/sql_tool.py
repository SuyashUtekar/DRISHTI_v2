import re
import json
import logging
from typing import Dict, Any, List, Tuple
import sqlparse
from sqlparse.sql import IdentifierList, Identifier
from sqlparse.tokens import Keyword, DML

from drishti.config import DEPT_ACCESS_REGISTRY
from drishti.utils.db_connections import postgres_client
from drishti.utils.llm import call_gemini

logger = logging.getLogger("drishti.tools.sql")

# List of allowed tables
ALLOWED_TABLES = [
    "bank_entities", "npa_accounts", "fraud_reports", 
    "bank_inspection_reports", "penalty_orders", 
    "rbi_circulars_registry", "digital_payment_metrics",
    "v_bank_risk_summary", "v_fraud_delay_violations", "v_uncomplied_penalties"
]

def extract_tables_sqlparse(sql: str) -> List[str]:
    """
    Statically extracts table names from a SELECT query using sqlparse.
    """
    parsed = sqlparse.parse(sql)
    if not parsed:
        return []
    
    tables = []
    # Helper to traverse tokens recursively
    def traverse(tokens):
        from_seen = False
        for token in tokens:
            if token.is_group:
                traverse(token.tokens)
            elif token.ttype is Keyword and token.value.upper() == 'FROM':
                from_seen = True
            elif from_seen:
                if token.is_group:
                    for sub_token in token.tokens:
                        if isinstance(sub_token, Identifier):
                            tables.append(sub_token.get_real_name())
                        elif isinstance(sub_token, IdentifierList):
                            for identifier in sub_token.get_identifiers():
                                tables.append(identifier.get_real_name())
                    from_seen = False
                elif isinstance(token, Identifier):
                    tables.append(token.get_real_name())
                    from_seen = False
                elif token.ttype is Keyword:
                    # e.g. JOIN
                    pass
    
    traverse(parsed[0].tokens)
    # Filter out None and lowercase
    return list(set([t.lower() for t in tables if t]))

def enforce_sql_guards(sql: str, dept: str) -> Tuple[bool, str, str]:
    """
    Enforces the SQL guard rails: returns (is_safe, error_msg, modified_sql)
    """
    # 1. Clean query
    sql_clean = sql.strip().replace(";", "")
    
    # 2. sqlparse DML check
    parsed = sqlparse.parse(sql_clean)
    if not parsed:
        return False, "Failed to parse SQL statement.", sql
        
    stmt = parsed[0]
    if stmt.get_type() != 'SELECT':
        return False, "Security block: Only SELECT queries are permitted.", sql
        
    # 3. Blocked keywords check
    blocked_keywords = ["DROP", "DELETE", "UPDATE", "INSERT", "TRUNCATE", "ALTER", "GRANT", "EXEC"]
    for tok in stmt.flatten():
        if tok.ttype in Keyword or tok.ttype in DML:
            if tok.value.upper() in blocked_keywords:
                return False, f"Security block: Forbidden keyword '{tok.value}' detected.", sql

    # 4. Extract and verify tables
    tables = extract_tables_sqlparse(sql_clean)
    # Fallback basic regex search if sqlparse returned nothing
    if not tables:
        tables = re.findall(r"\bFROM\s+([a-zA-Z_0-9]+)\b", sql_clean, re.IGNORECASE)
        tables = [t.lower() for t in tables]
        
    for table in tables:
        if table not in ALLOWED_TABLES:
            return False, f"Security block: Access to unauthorized table/view '{table}' is prohibited.", sql
            
    # 5. Department restricted tables check
    dept_rules = DEPT_ACCESS_REGISTRY.get(dept, DEPT_ACCESS_REGISTRY["DEPT_EXEC"])
    restricted_tables = dept_rules.get("restricted_tables", [])
    for table in tables:
        if table in restricted_tables:
            return False, f"Department '{dept}' is not authorized to access table '{table}'.", sql

    # 6. Apply column masking (PII) if SELECT * is used or explicit columns are selected
    masked_fields = dept_rules.get("masked_fields", [])
    modified_sql = sql_clean
    for field in masked_fields:
        # Simple string replacement for masked columns: e.g. borrower_name -> '[MASKED]' AS borrower_name
        # Note: In production, we'd use a more sophisticated SQL rewriter.
        pattern = r"\b" + re.escape(field) + r"\b"
        if re.search(pattern, modified_sql, re.IGNORECASE):
            modified_sql = re.sub(
                pattern, 
                f"'[MASKED]' AS {field}", 
                modified_sql, 
                flags=re.IGNORECASE
            )

    # 7. Inject LIMIT 500 if missing
    if "LIMIT" not in modified_sql.upper():
        modified_sql = f"{modified_sql} LIMIT 500"
        
    return True, "", modified_sql + ";"

def execute_nl_sql(query: str, decomposition: Dict[str, Any], dept: str) -> Dict[str, Any]:
    """
    Generates and executes SQL query based on NL description and filters.
    """
    # Build schema context for prompt
    schema_context = """
    TABLES SCHEMA:
    1. bank_entities (bank_id VARCHAR(10) PRIMARY KEY, bank_name VARCHAR(100), bank_type VARCHAR(30), hq_city VARCHAR(50), total_assets_cr DECIMAL(14,2), license_status VARCHAR(20), rbi_zone VARCHAR(20), registered_on DATE)
    2. npa_accounts (account_id VARCHAR(15) PRIMARY KEY, bank_id VARCHAR(10) REFERENCES bank_entities, borrower_name VARCHAR(100), borrower_type VARCHAR(20), loan_type VARCHAR(30), sanctioned_amt_cr DECIMAL(10,2), outstanding_amt_cr DECIMAL(10,2), dpd INTEGER, npa_category VARCHAR(20), classification_date DATE, provisioning_pct DECIMAL(5,2), city VARCHAR(50), sector VARCHAR(40))
    3. fraud_reports (fraud_id VARCHAR(15) PRIMARY KEY, bank_id VARCHAR(10) REFERENCES bank_entities, account_id VARCHAR(15), fraud_type VARCHAR(40), amount_cr DECIMAL(10,2), detected_date DATE, reported_date DATE, reporting_delay_days INTEGER, fir_filed BOOLEAN, recovery_amt_cr DECIMAL(10,2), status VARCHAR(20), sarfaesi_applied BOOLEAN)
    4. bank_inspection_reports (inspection_id VARCHAR(15) PRIMARY KEY, bank_id VARCHAR(10) REFERENCES bank_entities, inspection_year INTEGER, inspection_type VARCHAR(20), camels_rating INTEGER, capital_score INTEGER, asset_score INTEGER, mgmt_score INTEGER, earnings_score INTEGER, liquidity_score INTEGER, systems_score INTEGER, major_findings TEXT, corrective_action_required BOOLEAN, next_inspection_due DATE)
    5. penalty_orders (penalty_id VARCHAR(15) PRIMARY KEY, bank_id VARCHAR(10) REFERENCES bank_entities, penalty_date DATE, violation_type VARCHAR(60), penalty_amt_lakh DECIMAL(8,2), circular_ref VARCHAR(30) REFERENCES rbi_circulars_registry, compliance_deadline DATE, complied BOOLEAN, remarks TEXT)
    6. rbi_circulars_registry (circular_ref VARCHAR(30) PRIMARY KEY, circular_title VARCHAR(200), issued_date DATE, department VARCHAR(50), subject VARCHAR(200))
    7. digital_payment_metrics (metric_id SERIAL PRIMARY KEY, bank_id VARCHAR(10) REFERENCES bank_entities, month DATE, upi_txn_count BIGINT, upi_txn_val_cr DECIMAL(14,2), neft_txn_count BIGINT, rtgs_txn_val_cr DECIMAL(14,2), failed_txn_pct DECIMAL(5,2), system_uptime_pct DECIMAL(5,2), cyber_incidents INTEGER)
    
    VIEWS SCHEMA:
    - v_bank_risk_summary (bank_id, bank_name, total_npa_outstanding_cr, total_fraud_amount_cr)
    - v_fraud_delay_violations (fraud_reports rows where reporting_delay_days > 21)
    - v_uncomplied_penalties (penalty_orders rows where complied = FALSE)
    """

    prompt = f"""
    You are a PostgreSQL database analyst for the Reserve Bank of India.
    Given the schema below, translate the natural language query into a valid SQL SELECT statement.
    Do not output any explanations or markup besides the query itself.
    
    {schema_context}
    
    Extracted filters: {json.dumps(decomposition.get("filters", {}))}
    User department: {dept}
    User Query: "{query}"
    
    Generate the SQL SELECT query:
    """

    # Mock SQL in case LLM is offline
    mock_sql = "SELECT * FROM bank_entities LIMIT 10;"
    # Custom mocks for sample queries to make it extra cool
    if "npa" in query.lower() or "outstanding" in query.lower():
        mock_sql = "SELECT bank_id, SUM(outstanding_amt_cr) as total_outstanding FROM npa_accounts GROUP BY bank_id ORDER BY total_outstanding DESC LIMIT 10;"
    elif "fraud" in query.lower() or "delay" in query.lower():
        mock_sql = "SELECT * FROM v_fraud_delay_violations LIMIT 10;"
    elif "penalty" in query.lower() or "circular" in query.lower():
        mock_sql = "SELECT * FROM penalty_orders ORDER BY penalty_amt_lakh DESC LIMIT 10;"

    sql_output = call_gemini(
        prompt=prompt,
        system_instruction="Generate only standard PostgreSQL queries. Wrap in no formatting, just raw SQL.",
        mock_data=mock_sql
    )

    # Clean code fences
    sql_query = sql_output.strip().replace("```sql", "").replace("```", "").strip()

    # Enforce secure guards
    is_safe, error_msg, modified_sql = enforce_sql_guards(sql_query, dept)
    
    if not is_safe:
        return {
            "success": False,
            "sql": sql_query,
            "error": error_msg,
            "rows": []
        }

    try:
        rows = postgres_client.execute_query(modified_sql)
        return {
            "success": True,
            "sql": modified_sql,
            "rows": rows,
            "row_count": len(rows),
            "error": None
        }
    except Exception as e:
        logger.error(f"SQL execution failed: {e}")
        return {
            "success": False,
            "sql": modified_sql,
            "rows": [],
            "error": f"Database Execution Error: {e}"
        }
