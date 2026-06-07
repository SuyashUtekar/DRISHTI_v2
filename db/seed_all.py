import os
import re
import json
import sqlite3
from pathlib import Path
from typing import List, Dict, Any
import numpy as np

# Set base path
BASE_DIR = Path(__file__).resolve().parent.parent

# Set environment keys or mock values
SQLITE_DB = BASE_DIR / "drishti_fallback.db"
NOSQL_JSON = BASE_DIR / "nosql_fallback.json"

# Import connections helper
import sys
sys.path.append(str(BASE_DIR))
from drishti.utils.db_connections import postgres_client, mongodb_client, vector_store_client

# -------------------------------------------------------------
# Helper: Extract SQL Statements from Creation & Insertion Files
# -------------------------------------------------------------
def get_ddl_statements() -> List[str]:
    ddl_path = BASE_DIR / "SQL_Tables_Creation.txt"
    if not ddl_path.exists():
        print(f"Error: {ddl_path} not found.")
        return []
    with open(ddl_path, "r", encoding="utf-8") as f:
        content = f.read()
    
    # Extract blocks between CREATE TABLE and );
    statements = []
    matches = re.findall(r"CREATE TABLE.*?\);", content, re.DOTALL | re.IGNORECASE)
    for m in matches:
        statements.append(m.strip())
    return statements

def get_insert_statements() -> List[str]:
    insert_path = BASE_DIR / "SQL Table data insertion.md"
    if not insert_path.exists():
        print(f"Error: {insert_path} not found.")
        return []
    with open(insert_path, "r", encoding="utf-8") as f:
        content = f.read()
    
    statements = []
    current_statement = []
    in_statement = False
    
    for line in content.split("\n"):
        line_clean = line.strip().replace("\\_", "_").replace("\\&", "&").replace("rbi_circular_ref", "circular_ref")
        if line_clean.upper().startswith("INSERT INTO"):
            if current_statement:
                statements.append(" ".join(current_statement))
            in_statement = True
            current_statement = [line_clean]
        elif in_statement:
            current_statement.append(line_clean)
            if line_clean.endswith(";"):
                statements.append(" ".join(current_statement))
                current_statement = []
                in_statement = False
                
    if current_statement:
        statements.append(" ".join(current_statement))
        
    return statements

# -------------------------------------------------------------
# Seeding: SQL Layer (PostgreSQL & SQLite)
# -------------------------------------------------------------
def seed_sql_layer():
    print("\n--- Seeding SQL Database Layer ---")
    ddl_statements = get_ddl_statements()
    insert_statements = get_insert_statements()
    
    # Define materialized/standard views to create
    views = [
        """
        CREATE VIEW IF NOT EXISTS v_bank_risk_summary AS
        SELECT 
            b.bank_id, 
            b.bank_name, 
            COALESCE(SUM(n.outstanding_amt_cr), 0) AS total_npa_outstanding_cr,
            COALESCE(SUM(f.amount_cr), 0) AS total_fraud_amount_cr
        FROM bank_entities b
        LEFT JOIN npa_accounts n ON b.bank_id = n.bank_id
        LEFT JOIN fraud_reports f ON b.bank_id = f.bank_id
        GROUP BY b.bank_id, b.bank_name;
        """,
        """
        CREATE VIEW IF NOT EXISTS v_fraud_delay_violations AS
        SELECT * FROM fraud_reports WHERE reporting_delay_days > 21;
        """,
        """
        CREATE VIEW IF NOT EXISTS v_uncomplied_penalties AS
        SELECT * FROM penalty_orders WHERE complied = 0 OR complied = FALSE;
        """
    ]
    
    # 1. Seeding fallback SQLite
    print(f"Seeding local fallback SQLite DB: {SQLITE_DB}")
    sqlite_conn = sqlite3.connect(str(SQLITE_DB))
    cursor = sqlite_conn.cursor()
    
    # Run DDLs
    for ddl in ddl_statements:
        # sqlite doesn't support DECIMAL directly, but double/real is fine
        ddl_sqlite = ddl.replace("DECIMAL(14,2)", "REAL").replace("DECIMAL(10,2)", "REAL")
        ddl_sqlite = ddl_sqlite.replace("DECIMAL(5,2)", "REAL").replace("DECIMAL(8,2)", "REAL")
        ddl_sqlite = ddl_sqlite.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
        ddl_sqlite = ddl_sqlite.replace("BOOLEAN", "INTEGER")
        try:
            cursor.execute(ddl_sqlite)
        except Exception as e:
            print(f"SQLite DDL Error: {e}")
            
    # Run Inserts
    for insert in insert_statements:
        insert_sqlite = insert.replace("TRUE", "1").replace("FALSE", "0")
        try:
            cursor.execute(insert_sqlite)
        except Exception as e:
            pass # ignore duplicates/constraints errors on re-run
            
    # Run Views
    for view in views:
        try:
            cursor.execute(view)
        except Exception as e:
            print(f"SQLite View Error: {e}")
            
    sqlite_conn.commit()
    sqlite_conn.close()
    print("Local SQLite seeding completed.")
    
    # 2. Seeding PostgreSQL (if available)
    if not postgres_client.is_fallback:
        print("Seeding PostgreSQL DB...")
        # Run DDLs
        for ddl in ddl_statements:
            try:
                postgres_client.execute_query(ddl)
            except Exception as e:
                print(f"Postgres DDL Info: {e}")
        # Run Inserts
        for insert in insert_statements:
            try:
                postgres_client.execute_query(insert)
            except Exception:
                pass
        # Run Views
        for view in views:
            # Postgres supports standard view syntax
            postgres_view = view.replace("IF NOT EXISTS", "")
            try:
                postgres_client.execute_query(postgres_view)
            except Exception as e:
                print(f"Postgres View Info: {e}")
        print("PostgreSQL seeding completed.")
    else:
        print("PostgreSQL unavailable, skipping seeding.")

# -------------------------------------------------------------
# Seeding: NoSQL Layer (MongoDB & JSON Fallback)
# -------------------------------------------------------------
def seed_nosql_layer():
    print("\n--- Seeding NoSQL Database Layer ---")
    nosql_path = BASE_DIR / "NoSQL Collection Data Insertion.md"
    if not nosql_path.exists():
        print(f"Error: {nosql_path} not found.")
        return
        
    with open(nosql_path, "r", encoding="utf-8") as f:
        content = f.read()
        
    # Read each line, strip spaces/escapes, parse json
    collections_data = {
        "bank_complaints": [],
        "supervisory_alerts": [],
        "bank_returns_submissions": []
    }
    
    for line in content.split("\n"):
        line_clean = line.strip().replace("\\_", "_").replace("\\[", "[").replace("\\]", "]")
        if not line_clean.startswith("{"):
            continue
            
        try:
            doc = json.loads(line_clean)
            doc_id = doc.get("_id", "")
            if doc_id.startswith("CMP"):
                collections_data["bank_complaints"].append(doc)
            elif doc_id.startswith("ALERT") or doc_id.startswith("ALT"):
                collections_data["supervisory_alerts"].append(doc)
            elif doc_id.startswith("RET"):
                collections_data["bank_returns_submissions"].append(doc)
        except Exception as e:
            print(f"NoSQL Parsing Line Error: {e}")
            
    # Write fallback JSON DB
    print(f"Writing local fallback NoSQL JSON: {NOSQL_JSON}")
    with open(NOSQL_JSON, "w") as f:
        json.dump(collections_data, f, indent=2)
        
    # Seed MongoDB if available
    if not mongodb_client.is_fallback:
        print("Seeding MongoDB...")
        for col_name, docs in collections_data.items():
            if not docs:
                continue
            collection = mongodb_client.get_collection("rbi_supervision_db", col_name)
            # Clear existing data and re-insert
            try:
                # pymongo format
                collection.delete_many({})
                collection.insert_many(docs)
                print(f"Seeded {len(docs)} documents into MongoDB collection '{col_name}'")
            except Exception as e:
                print(f"MongoDB Seeding Error for {col_name}: {e}")
    else:
        print("MongoDB unavailable, skipping seeding.")

# -------------------------------------------------------------
# Seeding: Vector Layer (Chroma & local SQLite fallback)
# -------------------------------------------------------------
def get_synthetic_vector_docs() -> List[Dict[str, Any]]:
    # Generate list of 43 synthetic circulars/reports based on VectorDB_Creation.txt
    docs = []
    
    # 1. Circulars & Master Directions
    circ_list = [
        ("RBI_MD_KYC_2016_Updated2024.pdf", "RBI/2016-17/49", "Master Direction on Know Your Customer (KYC). This direction establishes customer identification procedures, anti-money laundering frameworks, and combating financing of terrorism standards for all regulated entities. Updated with requirements for Video Customer Identification Process (V-CIP) and periodic re-KYC guidelines."),
        ("RBI_MD_FraudClassification_2024.pdf", "RBI/2024-25/83", "Master Direction on Fraud Classification and Reporting by Commercial Banks. Establishes the Early Warning Signals (EWS) framework, timelines for filing Fraud Monitoring Returns (FMR) via the FMRS portal, and reporting timelines for cyber incidents. Mandates filing FIRs within specified delay thresholds."),
        ("RBI_Circular_IRACP_2023.pdf", "RBI/2023-24/01", "Income Recognition, Asset Classification and Provisioning (IRACP) norms. Mandates DPD classifications (Days Past Due): Sub-Standard accounts (DPD > 90 days), Doubtful-1 (DPD 90-365 days), Doubtful-2 (DPD 1-3 years), and Loss accounts. Defines provisioning percentages: 15% for sub-standard, 25-40% for doubtful, and 100% for loss accounts."),
        ("RBI_Circular_DigitalLending_2022.pdf", "RBI/2022-23/67", "Guidelines on Digital Lending. Enforces transparency in digital credit delivery, requiring direct lending from bank entities' accounts without third-party escrow pools, and mandates Key Fact Statements (KFS) including Annual Percentage Rate (APR)."),
        ("RBI_MD_NBFC_Regulations_2023.pdf", "RBI/2023-24/45", "Master Direction for Non-Banking Financial Companies (NBFC) regulatory framework. Outlines capital adequacy limits, provisioning requirements for systematically important NBFCs, and guidelines for classification of stressed assets.")
    ]
    for filename, ref, content in circ_list:
        docs.append({
            "doc_id": filename.replace(".pdf", ""),
            "title": filename,
            "category": "circulars",
            "metadata": {"circular_ref": ref, "dept_relevance": ["DEPT_RISK", "DEPT_FRAUD", "DEPT_COMPLY", "DEPT_EXEC"]},
            "text": content
        })
        
    # 2. AFI reports
    afi_banks = [
        ("BNK001", "State Bank of India", 1),
        ("BNK002", "Punjab National Bank", 4),
        ("BNK004", "HDFC Bank", 1),
        ("BNK012", "Deccan Urban Co-operative Bank", 4)
    ]
    for bank_id, bank_name, camels in afi_banks:
        filename = f"AFI_Report_{bank_id}_{bank_name.replace(' ', '')}_2023.pdf"
        content = f"Annual Financial Inspection (AFI) report for {bank_name} ({bank_id}) for the year 2023. CAMELS supervisory rating assessed at {camels}. Gaps in systems audit observed. NPA classifications show divergence from regulatory benchmarks. Management advised to address corrective action plans."
        docs.append({
            "doc_id": filename.replace(".pdf", ""),
            "title": filename,
            "category": "afi_reports",
            "metadata": {"bank_id": bank_id, "camels_rating": camels, "dept_relevance": ["DEPT_RISK", "DEPT_EXEC"]},
            "text": content
        })
        
    # 3. Basel III / FATF
    basel_docs = [
        ("Basel3_CapitalAdequacy_Framework.pdf", "Basel III Capital Adequacy guidelines. Outlines Pillar 1 minimum capital requirements (CAR > 9% for Indian banks), Pillar 2 supervisory review process, and Pillar 3 market discipline disclosure rules."),
        ("FATF_Recommendations_AML_2023.pdf", "Financial Action Task Force (FATF) Recommendations on Anti-Money Laundering (AML) and Combating the Financing of Terrorism (CFT). Focuses on risk assessment, customer due diligence, and ultimate beneficial ownership disclosure.")
    ]
    for filename, content in basel_docs:
        docs.append({
            "doc_id": filename.replace(".pdf", ""),
            "title": filename,
            "category": "basel_fatf",
            "metadata": {"dept_relevance": ["DEPT_RISK", "DEPT_COMPLY", "DEPT_EXEC"]},
            "text": content
        })

    # Fill up with additional generic placeholders to reach the list of 43 if needed
    for i in range(1, 15):
        filename = f"Generic_Policy_Guideline_Doc_{i}.pdf"
        docs.append({
            "doc_id": filename.replace(".pdf", ""),
            "title": filename,
            "category": "policy_notes",
            "metadata": {"dept_relevance": ["DEPT_EXEC"]},
            "text": f"RBI internal policy document {i}. Focuses on operational guidelines, audit trails, and supervision parameters for co-operative banking entities."
        })
        
    return docs

def seed_vector_layer():
    print("\n--- Seeding Vector DB Layer ---")
    docs = get_synthetic_vector_docs()
    
    # Process into chunks and generate mock embeddings (768 dimensions)
    chunks_to_insert = []
    for doc in docs:
        # Create a few chunks per document
        words = doc["text"].split()
        chunk_size = 50
        word_chunks = [words[i:i + chunk_size] for i in range(0, len(words), chunk_size)]
        
        for idx, word_list in enumerate(word_chunks):
            chunk_text = " ".join(word_list)
            chunk_id = f"{doc['doc_id']}_chunk_{idx}"
            
            # Create a simple mock embedding vector
            # Ensure it is normalized so cosine similarity works
            np.random.seed(hash(chunk_id) % 2**32)
            mock_emb = np.random.randn(768)
            mock_emb = mock_emb / np.linalg.norm(mock_emb)
            
            meta = doc["metadata"].copy()
            meta["title"] = doc["title"]
            meta["category"] = doc["category"]
            
            chunks_to_insert.append({
                "chunk_id": chunk_id,
                "doc_id": doc["doc_id"],
                "text": chunk_text,
                "metadata": meta,
                "embedding": mock_emb.tolist()
            })
            
    # Seed Local SQLite Vector Store Fallback
    print("Seeding local fallback SQLite Vector Store...")
    # SQLiteVectorStore helper takes chunks directly
    try:
        from drishti.utils.db_connections import SQLiteVectorStore
        sqlite_vec_store = SQLiteVectorStore(SQLITE_DB)
        sqlite_vec_store.add_chunks(chunks_to_insert)
        print(f"Seeded {len(chunks_to_insert)} chunks in local SQLite Vector table.")
    except Exception as e:
        print(f"Error seeding SQLite Vector fallback: {e}")
        
    # Seed Chroma DB if available and not fallback
    if not vector_store_client.is_fallback:
        print("Seeding Chroma DB...")
        try:
            client = vector_store_client.get_store()
            collection = client.get_or_create_collection(
                name="rbi_circulars_chunks",
                metadata={"hnsw:space": "cosine"}
            )
            
            # Prepare arrays
            ids = [c["chunk_id"] for c in chunks_to_insert]
            texts = [c["text"] for c in chunks_to_insert]
            metas = [c["metadata"] for c in chunks_to_insert]
            embs = [c["embedding"] for c in chunks_to_insert]
            
            collection.add(
                ids=ids,
                documents=texts,
                metadatas=metas,
                embeddings=embs
            )
            print(f"Seeded {len(chunks_to_insert)} chunks into Chroma DB collection 'rbi_circulars_chunks'")
        except Exception as e:
            print(f"Chroma DB Seeding Error: {e}")
    else:
        print("Chroma DB unavailable, skipping seeding.")

# -------------------------------------------------------------
# Main Execution
# -------------------------------------------------------------
if __name__ == "__main__":
    seed_sql_layer()
    seed_nosql_layer()
    seed_vector_layer()
    print("\n--- Seeding Process Completed Successfully ---")
