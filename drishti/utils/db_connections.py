import os
import json
import sqlite3
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional
import numpy as np

# Configure logger
logger = logging.getLogger("drishti.db")
logging.basicConfig(level=logging.INFO)

# Load configuration
from drishti.config import (
    POSTGRES_URI, MONGODB_URI, REDIS_URI,
    SQLITE_DB_PATH, NOSQL_JSON_PATH, CHROMA_PERSIST_DIR
)

# -------------------------------------------------------------
# 1. PostgreSQL & SQLite Fallback
# -------------------------------------------------------------
class PostgresConnection:
    def __init__(self):
        self.is_fallback = False
        self.conn = None
        self._initialize()

    def _initialize(self):
        try:
            # Check if asyncpg / psycopg2 is installed and DB is running
            import psycopg2
            self.conn_str = POSTGRES_URI
            # Try to connect with 1s timeout
            self.conn = psycopg2.connect(self.conn_str, connect_timeout=1)
            logger.info("Successfully connected to PostgreSQL database.")
        except Exception as e:
            logger.warning(f"PostgreSQL connection failed: {e}. Falling back to SQLite local database.")
            self.is_fallback = True
            self.conn = sqlite3.connect(str(SQLITE_DB_PATH), check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            logger.info(f"Connected to local SQLite database at {SQLITE_DB_PATH}")

    def get_connection(self):
        if self.is_fallback:
            # Reconnect or return local sqlite conn
            conn = sqlite3.connect(str(SQLITE_DB_PATH), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            return conn
        else:
            import psycopg2
            try:
                # Test connection
                self.conn.cursor().execute("SELECT 1")
                return self.conn
            except Exception:
                # Reconnect
                self.conn = psycopg2.connect(self.conn_str, connect_timeout=1)
                return self.conn

    def execute_query(self, query: str, params: tuple = ()) -> List[Dict[str, Any]]:
        conn = self.get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(query, params)
            if cursor.description is None:
                conn.commit()
                return []
            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()
            # If sqlite, row objects can be cast to dict
            if self.is_fallback:
                return [dict(row) for row in rows]
            else:
                return [dict(zip(columns, row)) for row in rows]
        except Exception as e:
            logger.error(f"SQL execution error: {e}")
            raise e
        finally:
            cursor.close()
            if self.is_fallback:
                conn.close()

# Singleton instance
postgres_client = PostgresConnection()

# -------------------------------------------------------------
# 2. MongoDB & TinyDB/JSON Fallback
# -------------------------------------------------------------
class MockMongoCollection:
    def __init__(self, name: str, db_file: Path):
        self.name = name
        self.db_file = db_file

    def _read_data(self) -> List[Dict[str, Any]]:
        if not self.db_file.exists():
            return []
        try:
            with open(self.db_file, "r") as f:
                data = json.load(f)
                return data.get(self.name, [])
        except Exception:
            return []

    def _write_data(self, data: List[Dict[str, Any]]):
        all_data = {}
        if self.db_file.exists():
            try:
                with open(self.db_file, "r") as f:
                    all_data = json.load(f)
            except Exception:
                pass
        all_data[self.name] = data
        with open(self.db_file, "w") as f:
            json.dump(all_data, f, indent=2)

    def insert_many(self, documents: List[Dict[str, Any]]):
        data = self._read_data()
        data.extend(documents)
        self._write_data(data)

    def insert_one(self, document: Dict[str, Any]):
        self.insert_many([document])

    def find(self, filter_dict: Dict[str, Any] = None, projection: Dict[str, Any] = None) -> List[Dict[str, Any]]:
        data = self._read_data()
        filtered = []
        for doc in data:
            match = True
            if filter_dict:
                for k, v in filter_dict.items():
                    # Basic equality matching (handles simple nested filters and standard fields)
                    if "." in k:
                        parts = k.split(".")
                        curr = doc
                        for p in parts:
                            if isinstance(curr, dict) and p in curr:
                                curr = curr[p]
                            else:
                                curr = None
                        if curr != v:
                            match = False
                            break
                    elif doc.get(k) != v:
                        match = False
                        break
            if match:
                # Apply projection
                if projection:
                    projected_doc = {}
                    exclude_mode = all(val == 0 for val in projection.values())
                    if exclude_mode:
                        projected_doc = {key: val for key, val in doc.items() if key not in projection}
                    else:
                        for pk, pval in projection.items():
                            if pval == 1 and pk in doc:
                                projected_doc[pk] = doc[pk]
                        # Keep _id by default unless explicitly excluded
                        if "_id" in doc and projection.get("_id") != 0:
                            projected_doc["_id"] = doc["_id"]
                    filtered.append(projected_doc)
                else:
                    filtered.append(doc.copy())
        return filtered

    def aggregate(self, pipeline: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        # A simple mock aggregator that supports basic $match, $group, $limit, $project
        docs = self._read_data()
        for stage in pipeline:
            if "$match" in stage:
                match_filter = stage["$match"]
                temp_docs = []
                for doc in docs:
                    m = True
                    for k, v in match_filter.items():
                        if isinstance(v, dict):
                            # Handles simple comparison operators
                            val = doc.get(k)
                            if "$gte" in v and not (val is not None and val >= v["$gte"]): m = False
                            elif "$lte" in v and not (val is not None and val <= v["$lte"]): m = False
                            elif "$in" in v and not (val in v["$in"]): m = False
                        elif doc.get(k) != v:
                            m = False
                    if m:
                        temp_docs.append(doc)
                docs = temp_docs
            elif "$limit" in stage:
                docs = docs[:stage["$limit"]]
            elif "$project" in stage:
                proj = stage["$project"]
                temp_docs = []
                for doc in docs:
                    p_doc = {}
                    for pk, pval in proj.items():
                        if pval == 1 and pk in doc:
                            p_doc[pk] = doc[pk]
                        elif isinstance(pval, str) and pval.startswith("$"):
                            ref_field = pval[1:]
                            p_doc[pk] = doc.get(ref_field)
                    if "_id" in doc and proj.get("_id") != 0:
                        p_doc["_id"] = doc["_id"]
                    temp_docs.append(p_doc)
                docs = temp_docs
            elif "$group" in stage:
                # Very basic grouping
                group_spec = stage["$group"]
                group_id_spec = group_spec.get("_id")
                groups = {}
                for doc in docs:
                    # Resolve group key
                    g_val = None
                    if isinstance(group_id_spec, str) and group_id_spec.startswith("$"):
                        g_val = doc.get(group_id_spec[1:])
                    else:
                        g_val = group_id_spec
                    
                    if g_val not in groups:
                        groups[g_val] = []
                    groups[g_val].append(doc)
                
                temp_docs = []
                for g_key, group_docs in groups.items():
                    grouped_doc = {"_id": g_key}
                    for field, op_spec in group_spec.items():
                        if field == "_id":
                            continue
                        if isinstance(op_spec, dict):
                            op = list(op_spec.keys())[0]
                            val_expr = op_spec[op]
                            val_field = val_expr[1:] if isinstance(val_expr, str) and val_expr.startswith("$") else None
                            
                            vals = [d.get(val_field) for d in group_docs if val_field and d.get(val_field) is not None]
                            if op == "$sum":
                                grouped_doc[field] = sum(vals) if vals else 0
                            elif op == "$avg":
                                grouped_doc[field] = sum(vals)/len(vals) if vals else 0
                            elif op == "$min":
                                grouped_doc[field] = min(vals) if vals else None
                            elif op == "$max":
                                grouped_doc[field] = max(vals) if vals else None
                            elif op == "$push":
                                grouped_doc[field] = vals
                    temp_docs.append(grouped_doc)
                docs = temp_docs
        return docs

class MongoClient:
    def __init__(self):
        self.is_fallback = False
        self.client = None
        self._initialize()

    def _initialize(self):
        try:
            import pymongo
            self.client = pymongo.MongoClient(MONGODB_URI, serverSelectionTimeoutMS=1000)
            # Ping database
            self.client.server_info()
            logger.info("Successfully connected to MongoDB.")
        except Exception as e:
            logger.warning(f"MongoDB connection failed: {e}. Falling back to local JSON database.")
            self.is_fallback = True

    def get_collection(self, db_name: str, collection_name: str):
        if self.is_fallback:
            return MockMongoCollection(collection_name, NOSQL_JSON_PATH)
        else:
            return self.client[db_name][collection_name]

# Singleton instance
mongodb_client = MongoClient()

# -------------------------------------------------------------
# 3. Redis & In-Memory Fallback Cache
# -------------------------------------------------------------
class MockRedis:
    def __init__(self):
        self.store = {}

    def get(self, key: str) -> Optional[str]:
        return self.store.get(key)

    def set(self, key: str, value: str, ex: int = None):
        self.store[key] = str(value)
        # Note: Expiry is ignored in local mock for simplicity

    def delete(self, key: str):
        if key in self.store:
            del self.store[key]

    def keys(self, pattern: str = "*") -> List[str]:
        if pattern == "*":
            return list(self.store.keys())
        # Basic prefix matching
        prefix = pattern.replace("*", "")
        return [k for k in self.store.keys() if k.startswith(prefix)]

    def flushall(self):
        self.store.clear()

class RedisClient:
    def __init__(self):
        self.is_fallback = False
        self.redis = None
        self._initialize()

    def _initialize(self):
        try:
            import redis
            # Connect to Redis
            self.redis = redis.from_url(REDIS_URI, socket_timeout=1, decode_responses=True)
            self.redis.ping()
            logger.info("Successfully connected to Redis server.")
        except Exception as e:
            logger.warning(f"Redis connection failed: {e}. Falling back to In-Memory dictionary cache.")
            self.is_fallback = True
            self.redis = MockRedis()

    def get_client(self):
        return self.redis

# Singleton instance
redis_client = RedisClient()

# -------------------------------------------------------------
# 4. Chroma DB / SQLite Vector Store Fallback
# -------------------------------------------------------------
class SQLiteVectorStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._create_table()

    def _create_table(self):
        conn = sqlite3.connect(str(self.db_path))
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS vector_chunks (
                chunk_id TEXT PRIMARY KEY,
                doc_id TEXT,
                text TEXT,
                metadata_json TEXT,
                embedding_json TEXT
            )
        """)
        conn.commit()
        conn.close()

    def add_chunks(self, chunks: List[Dict[str, Any]]):
        conn = sqlite3.connect(str(self.db_path))
        cursor = conn.cursor()
        for chunk in chunks:
            cursor.execute(
                "INSERT OR REPLACE INTO vector_chunks VALUES (?, ?, ?, ?, ?)",
                (
                    chunk["chunk_id"],
                    chunk["doc_id"],
                    chunk["text"],
                    json.dumps(chunk["metadata"]),
                    json.dumps(chunk.get("embedding", []))
                )
            )
        conn.commit()
        conn.close()

    def search(self, query_vector: List[float], limit: int = 10, metadata_filter: Dict[str, Any] = None) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(str(self.db_path))
        cursor = conn.cursor()
        cursor.execute("SELECT chunk_id, doc_id, text, metadata_json, embedding_json FROM vector_chunks")
        rows = cursor.fetchall()
        conn.close()

        results = []
        for row in rows:
            chunk_id, doc_id, text, metadata_json, embedding_json = row
            metadata = json.loads(metadata_json)
            embedding = json.loads(embedding_json)

            # Apply metadata filters
            if metadata_filter:
                match = True
                for fk, fv in metadata_filter.items():
                    if isinstance(fv, list):
                        if metadata.get(fk) not in fv:
                            match = False
                    elif metadata.get(fk) != fv:
                        match = False
                if not match:
                    continue

            # Compute Cosine Similarity
            score = 0.0
            if query_vector and embedding:
                vec_q = np.array(query_vector)
                vec_e = np.array(embedding)
                dot = np.dot(vec_q, vec_e)
                norm_q = np.linalg.norm(vec_q)
                norm_e = np.linalg.norm(vec_e)
                if norm_q > 0 and norm_e > 0:
                    score = float(dot / (norm_q * norm_e))
            else:
                # Basic overlap text score as absolute fallback
                score = 0.0

            results.append({
                "chunk_id": chunk_id,
                "doc_id": doc_id,
                "text": text,
                "metadata": metadata,
                "score": score
            })

        # Sort by similarity score descending
        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:limit]

class VectorStore:
    def __init__(self):
        self.is_fallback = False
        self.client = None
        self._initialize()

    def _initialize(self):
        try:
            import chromadb
            # Try to connect to persistent Chroma DB
            self.client = chromadb.PersistentClient(path=str(CHROMA_PERSIST_DIR))
            # Test client
            self.client.list_collections()
            logger.info("Successfully initialized Chroma DB client.")
        except Exception as e:
            logger.warning(f"Chroma DB client initialization failed: {e}. Falling back to SQLite-based local Vector Store.")
            self.is_fallback = True
            self.client = SQLiteVectorStore(SQLITE_DB_PATH)

    def get_store(self):
        return self.client

# Singleton instance
vector_store_client = VectorStore()
