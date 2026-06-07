import os
import json
import logging
from typing import Dict, Any, Optional

import google.generativeai as genai
from google.generativeai.types import GenerationConfig

from drishti.config import GEMINI_API_KEY, LLM_MODEL_NAME

logger = logging.getLogger("drishti.llm")

# Configure Google Generative AI
if GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)
else:
    # Check if env variable is set
    api_key = os.getenv("GEMINI_API_KEY", "")
    if api_key:
        genai.configure(api_key=api_key)
    else:
        logger.warning("GEMINI_API_KEY is not set. All LLM nodes will run in mock mode.")

def call_gemini(
    prompt: str,
    system_instruction: Optional[str] = None,
    json_mode: bool = False,
    temperature: float = 0.1,
    mock_data: Optional[Dict[str, Any]] = None
) -> str:
    """
    Sends a request to the Gemini model and returns the text response.
    If Gemini API key is missing or fails, returns the provided mock_data as JSON.
    """
    # Check if we should run in mock mode
    has_key = os.getenv("GEMINI_API_KEY") or GEMINI_API_KEY
    if not has_key:
        if mock_data is not None:
            return json.dumps(mock_data) if json_mode else str(mock_data)
        return "{}" if json_mode else "Mock LLM Response: API Key missing."

    try:
        # Resolve model name: fallback to gemini-1.5-flash if gemini-3.5-flash is not available in SDK version
        model_name = LLM_MODEL_NAME
        try:
            model = genai.GenerativeModel(
                model_name=model_name,
                system_instruction=system_instruction
            )
        except Exception:
            # Fallback to standard gemini-1.5-flash if new model is not registered locally
            model_name = "gemini-1.5-flash"
            model = genai.GenerativeModel(
                model_name=model_name,
                system_instruction=system_instruction
            )

        gen_config = GenerationConfig(
            temperature=temperature,
            response_mime_type="application/json" if json_mode else "text/plain"
        )

        response = model.generate_content(
            prompt,
            generation_config=gen_config
        )
        return response.text
    except Exception as e:
        logger.error(f"Gemini API error: {e}. Falling back to mock data.")
        if mock_data is not None:
            return json.dumps(mock_data) if json_mode else str(mock_data)
        return "{}" if json_mode else f"Error: {e}"

def call_gemini_json(
    prompt: str,
    system_instruction: Optional[str] = None,
    temperature: float = 0.1,
    mock_data: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    Sends request to Gemini and returns parsed JSON dictionary.
    """
    response_str = call_gemini(
        prompt=prompt,
        system_instruction=system_instruction,
        json_mode=True,
        temperature=temperature,
        mock_data=mock_data
    )
    try:
        # Strip code fences if LLM accidentally added them in JSON mode
        clean_str = response_str.strip()
        if clean_str.startswith("```"):
            lines = clean_str.split("\n")
            if lines[0].startswith("```json") or lines[0].startswith("```"):
                clean_str = "\n".join(lines[1:-1]).strip()
        return json.loads(clean_str)
    except Exception as e:
        logger.error(f"Failed to parse LLM JSON response: {response_str}. Error: {e}")
        return mock_data or {}
