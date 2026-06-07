import os
import logging
import json
import re
from typing import Dict, Any, List, Optional
import numpy as np

from drishti.utils.db_connections import vector_store_client
from drishti.utils.llm import GEMINI_API_KEY
import google.generativeai as genai

logger = logging.getLogger("drishti.tools.vector")

# Simple local TF-IDF overlap search if embedding fails or key is missing
def compute_text_overlap_score(query: str, text: str) -> float:
    q_words = set(re.findall(r"\w+", query.lower()))
    t_words = set(re.findall(r"\w+", text.lower()))
    if not q_words:
        return 0.0
    overlap = q_words.intersection(t_words)
    return len(overlap) / len(q_words)

def execute_vector_search(query: str, paraphrases: List[str], dept: str, circular_ref: Optional[str] = None) -> Dict[str, Any]:
    """
    Executes two-stage hybrid vector search (BM25 overlap + Cosine Similarity).
    """
    logger.info(f"Executing vector search for query: {query}")
    
    # Resolve search strings
    search_query = query
    keyword_query = query
    if paraphrases and len(paraphrases) >= 2:
        search_query = paraphrases[0] # formal version
        keyword_query = paraphrases[1] # keyword dense version

    # 1. Resolve query vector embedding
    query_vector = []
    has_key = os_has_key = os.getenv("GEMINI_API_KEY") or GEMINI_API_KEY
    if has_key:
        try:
            # Ensure genai is configured
            genai.configure(api_key=os_has_key)
            result = genai.embed_content(
                model="models/text-embedding-004",
                content=search_query,
                task_type="retrieval_query"
            )
            query_vector = result.get('embedding', [])
        except Exception as e:
            logger.warning(f"Failed to generate Gemini query embedding: {e}")
            
    # 2. Build metadata filter based on department permissions and circular_ref
    # Regulated entities can only search files relevant to their department
    # For now we support filtering by circular_ref and generic topic matches
    meta_filter = {}
    if circular_ref:
        meta_filter["circular_ref"] = circular_ref
        
    # Execute search against vector client
    try:
        raw_results = []
        if vector_store_client.is_fallback:
            # Local SQLite Store search
            client = vector_store_client.get_store()
            raw_results = client.search(
                query_vector=query_vector,
                limit=50, # first stage candidate list
                metadata_filter=meta_filter if meta_filter else None
            )
        else:
            # Chroma DB client query
            client = vector_store_client.get_store()
            collection = client.get_collection("rbi_circulars_chunks")
            
            # Chroma filters
            where_clause = {}
            if circular_ref:
                where_clause["circular_ref"] = circular_ref
                
            # If query_vector exists, run ANN search
            if query_vector:
                results = collection.query(
                    query_embeddings=[query_vector],
                    n_results=10,
                    where=where_clause if where_clause else None
                )
                # Parse Chroma results
                ids = results["ids"][0]
                docs = results["documents"][0]
                metas = results["metadatas"][0]
                distances = results["distances"][0]
                
                for i in range(len(ids)):
                    # Chroma distances are typically L2 squared or cosine distance (1 - similarity)
                    # Convert to score where higher is better
                    score = 1.0 - distances[i]
                    raw_results.append({
                        "chunk_id": ids[i],
                        "text": docs[i],
                        "metadata": metas[i],
                        "score": score
                    })
            else:
                # Text-only fallback retrieve
                results = collection.get(where=where_clause if where_clause else None)
                ids = results["ids"]
                docs = results["documents"]
                metas = results["metadatas"]
                for i in range(len(ids)):
                    raw_results.append({
                        "chunk_id": ids[i],
                        "text": docs[i],
                        "metadata": metas[i],
                        "score": 0.0
                    })

        # 3. Two-Stage Reranking & Hybrid Scoring
        # Combines Vector Cosine Score (60%) + Text Word Overlap Score (40%)
        final_results = []
        for res in raw_results:
            text = res["text"]
            overlap_score = compute_text_overlap_score(keyword_query, text)
            
            vec_score = res["score"]
            # If no embeddings, vec_score is 0.0
            hybrid_score = (0.6 * vec_score) + (0.4 * overlap_score)
            
            res_item = res.copy()
            res_item["score"] = hybrid_score
            res_item["text_overlap"] = overlap_score
            res_item["vector_similarity"] = vec_score
            final_results.append(res_item)

        # Sort by hybrid score descending
        final_results.sort(key=lambda x: x["score"], reverse=True)
        top_results = final_results[:10]

        return {
            "success": True,
            "chunks": top_results,
            "chunk_count": len(top_results),
            "error": None
        }
        
    except Exception as e:
        logger.error(f"Vector search failed: {e}")
        return {
            "success": False,
            "chunks": [],
            "error": f"Vector search execution error: {e}"
        }
