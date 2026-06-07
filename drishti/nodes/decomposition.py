import logging
import re
from typing import Dict, Any, List
from drishti.state import RBIState
from drishti.utils.llm import call_gemini_json

logger = logging.getLogger("drishti.nodes.decomposition")

def extract_entities_regex(query: str) -> Dict[str, Any]:
    """
    Fallback regex-based entity extractor if SpaCy is not loaded.
    """
    entities = []
    filters = {}
    
    # 1. Detect Bank IDs (e.g. BNK001, BNK-001)
    bank_ids = re.findall(r"\bBNK-?\d{3}\b", query, re.IGNORECASE)
    if bank_ids:
        filters["bank_id"] = bank_ids[0].upper().replace("-", "")
        entities.append({"text": bank_ids[0], "label": "BANK_ID"})
        
    # 2. Detect numeric amounts (e.g. 10 cr, 5 lakh)
    amounts = re.findall(r"\b\d+(?:\.\d+)?\s*(?:cr|crore|lakh|L)\b", query, re.IGNORECASE)
    for amt in amounts:
        entities.append({"text": amt, "label": "AMOUNT"})
        # Parse numeric value
        num_match = re.search(r"\d+(?:\.\d+)?", amt)
        if num_match:
            val = float(num_match.group())
            if "cr" in amt.lower() or "crore" in amt.lower():
                filters["amount_cr"] = val
            elif "lakh" in amt.lower() or "L" in amt.lower():
                filters["amount_lakh"] = val

    # 3. Detect DPD (Days Past Due) values
    dpd_match = re.search(r"\b(?:dpd|days past due)\s*(?:>|<|=)?\s*(\d+)\b", query, re.IGNORECASE)
    if dpd_match:
        val = int(dpd_match.group(1))
        filters["dpd"] = val
        entities.append({"text": dpd_match.group(), "label": "DPD"})

    # 4. Detect Circular references (e.g. RBI/2023-24/85, RBI202425001)
    circ_refs = re.findall(r"\bRBI[A-Z0-9/-]+\b", query, re.IGNORECASE)
    for ref in circ_refs:
        # Check if it looks like a circular reference
        if any(char.isdigit() for char in ref):
            filters["circular_ref"] = ref.upper()
            entities.append({"text": ref, "label": "CIRCULAR_REF"})

    # 5. Detect NPA categories
    npa_cats = ["SUB_STANDARD", "DOUBTFUL_1", "DOUBTFUL_2", "LOSS", "SUB-STANDARD", "DOUBTFUL"]
    for cat in npa_cats:
        if re.search(r"\b" + cat + r"\b", query, re.IGNORECASE):
            clean_cat = cat.upper().replace("-", "_")
            filters["npa_category"] = clean_cat
            entities.append({"text": cat, "label": "NPA_CATEGORY"})

    # 6. Detect sectors
    sectors = ["INFRASTRUCTURE", "REAL_ESTATE", "AGRI", "TEXTILE", "MSME", "RETAIL"]
    for sec in sectors:
        if re.search(r"\b" + sec + r"\b", query, re.IGNORECASE):
            filters["sector"] = sec.upper()
            entities.append({"text": sec, "label": "SECTOR"})

    return {
        "entities": entities,
        "filters": filters,
        "sub_queries": [query]
    }

def decompose_and_paraphrase(state: RBIState) -> Dict[str, Any]:
    """
    LangGraph node: Extract entities/filters and generate paraphrases in parallel.
    Uses SpaCy if available, falling back to Regex parsing.
    """
    query = state["query"]
    logger.info(f"Decomposing query: {query}")
    
    # 1. Entity Extraction & Decomposition
    decomposition = None
    try:
        import spacy
        # Try to load singleton model
        try:
            nlp = spacy.load("en_core_web_sm")
        except OSError:
            # Fallback to local regex if model is not downloaded
            nlp = None
            
        if nlp:
            doc = nlp(query)
            # Basic SpaCy NER extraction
            entities = [{"text": ent.text, "label": ent.label_} for ent in doc.ents]
            # Use regex extractor for custom database filters
            reg_decomp = extract_entities_regex(query)
            decomposition = {
                "entities": entities + reg_decomp["entities"],
                "filters": reg_decomp["filters"],
                "sub_queries": reg_decomp["sub_queries"]
            }
    except Exception as e:
        logger.warning(f"SpaCy decomposition failed: {e}. Falling back to Regex parsing.")
        
    if not decomposition:
        decomposition = extract_entities_regex(query)

    # 2. Query Paraphrasing
    # We generate a formal version for Vector Search and a keyword-dense version for BM25
    formal_para = query
    keyword_para = query
    
    # Build prompt for Gemini to get high-quality paraphrases in JSON format
    prompt = f"""
    Given the user banking supervision query: "{query}"
    Generate two paraphrased versions:
    1. "formal": A formal, precise banking regulation version suitable for vector search on official guidelines.
    2. "keywords": A keyword-dense, lemmatized search string containing all key concepts and synonyms suitable for keyword indexes.

    Return the result in JSON format with keys: "formal" and "keywords".
    """
    
    mock_paraphrase = {
        "formal": f"List of regulatory violations or data matching: {query}",
        "keywords": f"rbi banking data {query}"
    }
    
    paraphrase_json = call_gemini_json(
        prompt=prompt,
        system_instruction="You are an expert NLP assistant at the Reserve Bank of India.",
        mock_data=mock_paraphrase
    )
    
    formal_para = paraphrase_json.get("formal", query)
    keyword_para = paraphrase_json.get("keywords", query)

    # Return state updates
    return {
        "decomposition": decomposition,
        "paraphrases": [formal_para, keyword_para],
        "audit_log": state["audit_log"] + [{"node": "decompose_and_paraphrase", "status": "completed"}]
    }
