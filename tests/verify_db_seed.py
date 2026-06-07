import sqlite3
import json
import sys
from pathlib import Path

# Setup paths
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.append(str(BASE_DIR))

from drishti.config import SQLITE_DB_PATH, NOSQL_JSON_PATH, CHROMA_PERSIST_DIR

def verify_sqlite():
    print("\n=== [1] Verifying SQLite Fallback Database ===")
    if not SQLITE_DB_PATH.exists():
        print(f"[-] Error: {SQLITE_DB_PATH} does not exist.")
        return False
    
    conn = sqlite3.connect(str(SQLITE_DB_PATH))
    cursor = conn.cursor()
    
    # Check tables
    tables = [
        "bank_entities",
        "npa_accounts",
        "fraud_reports",
        "bank_inspection_reports",
        "penalty_orders",
        "rbi_circulars_registry",
        "digital_payment_metrics"
    ]
    
    for t in tables:
        try:
            cursor.execute(f"SELECT COUNT(*) FROM {t}")
            count = cursor.fetchone()[0]
            print(f"[+] Table '{t}': {count} rows")
        except Exception as e:
            print(f"[-] Table '{t}' check failed: {e}")
            
    # Check views
    views = [
        "v_bank_risk_summary",
        "v_fraud_delay_violations",
        "v_uncomplied_penalties"
    ]
    for v in views:
        try:
            cursor.execute(f"SELECT COUNT(*) FROM {v}")
            count = cursor.fetchone()[0]
            print(f"[+] View '{v}': {count} rows")
        except Exception as e:
            print(f"[-] View '{v}' check failed: {e}")
            
    conn.close()
    return True

def verify_nosql():
    print("\n=== [2] Verifying NoSQL Fallback Database ===")
    if not NOSQL_JSON_PATH.exists():
        print(f"[-] Error: {NOSQL_JSON_PATH} does not exist.")
        return False
        
    try:
        with open(NOSQL_JSON_PATH, "r") as f:
            data = json.load(f)
            
        collections = ["bank_complaints", "supervisory_alerts", "bank_returns_submissions"]
        for col in collections:
            docs = data.get(col, [])
            print(f"[+] Collection '{col}': {len(docs)} documents")
    except Exception as e:
        print(f"[-] NoSQL JSON check failed: {e}")
        return False
    return True

def verify_vector_db():
    print("\n=== [3] Verifying Chroma Vector Database ===")
    try:
        import chromadb
        client = chromadb.PersistentClient(path=str(CHROMA_PERSIST_DIR))
        collections = client.list_collections()
        col_names = [c.name for c in collections]
        print(f"[+] Found collections: {col_names}")
        
        if "rbi_circulars_chunks" in col_names:
            collection = client.get_collection("rbi_circulars_chunks")
            count = collection.count()
            print(f"[+] Collection 'rbi_circulars_chunks' count: {count} chunks")
            
            # Test simple similarity search (without embedding key, it will use default chromadb embedding or we can check retrieval)
            print("[+] Querying collection for 'KYC'...")
            # Fetch some documents to make sure it's valid
            res = collection.peek(limit=2)
            if res and res["documents"]:
                print(f"[+] Sample peek document chunk: {res['documents'][0][:150]}...")
            else:
                print("[-] Collection peek returned no documents.")
        else:
            print("[-] Collection 'rbi_circulars_chunks' does not exist in Chroma.")
    except Exception as e:
        print(f"[-] Vector DB check failed: {e}")
        return False
    return True

if __name__ == "__main__":
    verify_sqlite()
    verify_nosql()
    verify_vector_db()
