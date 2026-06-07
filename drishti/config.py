import os
from pathlib import Path

# Base directory
BASE_DIR = Path(__file__).resolve().parent.parent

# Database Connection Settings
POSTGRES_URI = os.getenv("POSTGRES_URI", "postgresql://postgres:postgres@localhost:5432/rbi_supervision_db")
MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
REDIS_URI = os.getenv("REDIS_URI", "redis://localhost:6379/0")

# Fallback Local Files
SQLITE_DB_PATH = BASE_DIR / "drishti_fallback.db"
NOSQL_JSON_PATH = BASE_DIR / "nosql_fallback.json"
CHROMA_PERSIST_DIR = BASE_DIR / "drishti_vector_db"

# Gemini API Config
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
LLM_MODEL_NAME = "gemini-3.5-flash"  # standard models are gemini-1.5-flash or gemini-2.5-flash depending on SDK version. We will handle fallback gracefully.

# Department Access Control Registry
# Defines allowed sources/tables/collections and columns to be masked (PII) per department
DEPT_ACCESS_REGISTRY = {
    "DEPT_RISK": {
        "allowed_sources": ["sql", "vector"],
        "masked_fields": ["borrower_name"],
        "restricted_tables": ["fraud_reports"],
        "restricted_collections": ["bank_complaints"]
    },
    "DEPT_FRAUD": {
        "allowed_sources": ["sql", "nosql", "vector"],
        "masked_fields": [],
        "restricted_tables": ["digital_payment_metrics"],
        "restricted_collections": []
    },
    "DEPT_FINTECH": {
        "allowed_sources": ["sql", "nosql"],
        "masked_fields": ["borrower_name"],
        "restricted_tables": ["fraud_reports", "bank_inspection_reports"],
        "restricted_collections": []
    },
    "DEPT_EXEC": {
        "allowed_sources": ["sql", "nosql", "vector"],
        "masked_fields": [],
        "restricted_tables": [],
        "restricted_collections": []
    }
}
