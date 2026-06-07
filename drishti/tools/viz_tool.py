import logging
from typing import Dict, Any, List, Optional

logger = logging.getLogger("drishti.tools.viz")

def infer_chart_type(columns: List[str], row_count: int) -> str:
    """
    Infers chart type based on query output columns.
    """
    cols_lower = [c.lower() for c in columns]
    
    # 1. Time-series -> Line chart
    if any(c in cols_lower for c in ["month", "date", "year", "period"]):
        return "line"
        
    # 2. Categorical distribution (e.g. sectors) -> Pie / Donut
    if any(c in cols_lower for c in ["sector", "npa_category", "status", "fraud_type"]):
        return "pie"
        
    # 3. Bank comparisons -> Bar
    if any(c in cols_lower for c in ["bank_id", "bank_name", "borrower_name"]):
        return "bar"
        
    # 4. Standard default
    return "bar"

def generate_chart_spec(rows: List[Dict[str, Any]], query_type: str) -> Optional[Dict[str, Any]]:
    """
    Generates a Client-Side Chart.js configuration spec from raw rows.
    """
    if not rows:
        return None
        
    # Extract keys / columns
    columns = list(rows[0].keys())
    chart_type = infer_chart_type(columns, len(rows))
    
    # Identify X-axis label column and Y-axis value column
    label_col = None
    value_cols = []
    
    # Scan columns
    for col in columns:
        col_lower = col.lower()
        # Potential label columns
        if not label_col and any(lbl in col_lower for lbl in ["name", "id", "month", "date", "category", "type", "sector"]):
            label_col = col
        # Potential numeric value columns
        elif any(val in col_lower for val in ["amt", "amount", "val", "value", "count", "score", "pct", "delay"]):
            value_cols.append(col)
            
    # Default fallback selections
    if not label_col:
        label_col = columns[0]
    if not value_cols:
        # Fallback to any numeric column or count occurrences
        for col in columns:
            if isinstance(rows[0].get(col), (int, float)) and col != label_col:
                value_cols.append(col)
        if not value_cols:
            value_cols = [columns[-1]]
            
    # Extract data points
    labels = [str(r.get(label_col, "")) for r in rows]
    
    datasets = []
    # Vibrant HSL-based palettes for premium look
    colors = [
        {"bg": "rgba(200, 65, 10, 0.2)", "border": "rgba(200, 65, 10, 1)"},    # HSL tailored copper
        {"bg": "rgba(26, 92, 138, 0.2)", "border": "rgba(26, 92, 138, 1)"},    # HSL tailored blue
        {"bg": "rgba(45, 122, 79, 0.2)", "border": "rgba(45, 122, 79, 1)"},    # HSL tailored green
        {"bg": "rgba(123, 63, 160, 0.2)", "border": "rgba(123, 63, 160, 1)"}   # HSL tailored purple
    ]
    
    for idx, v_col in enumerate(value_cols[:3]): # Limit to top 3 value series
        data = []
        for r in rows:
            val = r.get(v_col, 0)
            data.append(float(val) if val is not None else 0.0)
            
        color = colors[idx % len(colors)]
        
        # Donut/Pie charts require multiple background colors for a single dataset
        if chart_type in ["pie", "doughnut"]:
            bg_list = [
                f"hsla({(i * 360 / max(1, len(rows))) % 360}, 70%, 50%, 0.6)"
                for i in range(len(rows))
            ]
            border_list = [
                f"hsla({(i * 360 / max(1, len(rows))) % 360}, 70%, 40%, 1)"
                for i in range(len(rows))
            ]
            datasets.append({
                "label": v_col,
                "data": data,
                "backgroundColor": bg_list,
                "borderColor": border_list,
                "borderWidth": 1
            })
        else:
            datasets.append({
                "label": v_col,
                "data": data,
                "backgroundColor": color["bg"],
                "borderColor": color["border"],
                "borderWidth": 1.5,
                "fill": chart_type == "line"
            })
            
    # Chart.js standard options configuration spec
    spec = {
        "type": "doughnut" if chart_type == "pie" else chart_type,
        "data": {
            "labels": labels,
            "datasets": datasets
        },
        "options": {
            "responsive": True,
            "maintainAspectRatio": False,
            "plugins": {
                "legend": {
                    "position": "top",
                    "labels": {"color": "#dde2ef", "font": {"family": "Instrument Sans"}}
                }
            },
            "scales": {}
        }
    }
    
    # Add grid scales for line/bar charts
    if chart_type in ["bar", "line"]:
        spec["options"]["scales"] = {
            "x": {
                "grid": {"color": "#1e2433"},
                "ticks": {"color": "#5a6380"}
            },
            "y": {
                "grid": {"color": "#1e2433"},
                "ticks": {"color": "#5a6380"}
            }
        }
        
    return spec
