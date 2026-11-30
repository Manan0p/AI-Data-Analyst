import json
import logging
from typing import Any, Literal
import pandas as pd
from langgraph.graph import END, StateGraph

from app.agents.state import AgentState
from app.analytics.anomalies import AnomalyService
from app.analytics.profiler import ProfileService
from app.charts.factory import ChartFactory
from app.config import settings
from app.database.registry import DatasetRegistry
from app.schemas.contracts import AnalysisResponse
from app.tools.pandas_tool import PandasTool
from app.tools.sql_tool import sql_tool

logger = logging.getLogger(__name__)


def _extract_last_message(state: AgentState) -> str:
    messages = state.get("messages", [])
    if not messages:
        return ""
    last = messages[-1]
    if isinstance(last, dict):
        return last.get("content", str(last))
    if hasattr(last, "content"):
        return str(last.content)
    return str(last)


def _format_conversation_history(state: AgentState, max_turns: int = 6) -> str:
    """Format prior conversation turns (excluding the current question) for LLM context."""
    messages = state.get("messages", [])
    if len(messages) <= 1:
        return ""
    prior = messages[:-1][-max_turns:]
    formatted: list[str] = []
    for m in prior:
        if isinstance(m, dict):
            role = str(m.get("role", "user")).upper()
            content = str(m.get("content", ""))
        elif hasattr(m, "content"):
            role = str(getattr(m, "type", "user")).upper()
            content = str(m.content)
        else:
            role = "MSG"
            content = str(m)
        if len(content) > 1200:
            content = content[:1200] + "... [truncated]"
        formatted.append(f"{role}: {content}")
    return "\n".join(formatted)


def _is_conversational_followup(msg: str, history_text: str) -> bool:
    """Detect pure rephrasing/explanation follow-ups that should use prior context directly."""
    if not history_text.strip():
        return False
    low = msg.strip().lower()
    if len(low) > 120:
        return False
    followup_phrases = (
        "simple language",
        "simpler",
        "in simple",
        "plain english",
        "explain that",
        "explain this",
        "what does that mean",
        "what does this mean",
        "summarize",
        "tl;dr",
        "tldr",
        "break that down",
        "elaborate",
        "tell me more",
        "why is that",
    )
    return any(p in low for p in followup_phrases)


def _call_llm_json(prompt: str) -> dict[str, Any] | None:
    """Call Gemini for JSON output, falling back to Groq on failure."""
    if settings.gemini_api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=settings.gemini_api_key)
            response = client.models.generate_content(
                model=settings.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            return json.loads(response.text)
        except Exception as exc:
            logger.warning("Gemini JSON call failed, trying Groq fallback: %s", exc)

    if settings.groq_api_key:
        try:
            from groq import Groq

            client = Groq(api_key=settings.groq_api_key)
            completion = client.chat.completions.create(
                model=settings.groq_model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
            )
            text = completion.choices[0].message.content or "{}"
            return json.loads(text)
        except Exception as exc:
            logger.warning("Groq JSON fallback failed: %s", exc)

    return None


def _call_llm_text(prompt: str) -> str | None:
    """Call Gemini for narrative synthesis, falling back to Groq on failure."""
    if settings.gemini_api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=settings.gemini_api_key)
            response = client.models.generate_content(
                model=settings.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.2),
            )
            text = (response.text or "").strip()
            if text:
                return text
        except Exception as exc:
            logger.warning("Gemini text synthesis failed, trying Groq fallback: %s", exc)

    if settings.groq_api_key:
        try:
            from groq import Groq

            client = Groq(api_key=settings.groq_api_key)
            completion = client.chat.completions.create(
                model=settings.groq_model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
            )
            text = (completion.choices[0].message.content or "").strip()
            if text:
                return text
        except Exception as exc:
            logger.warning("Groq text synthesis failed: %s", exc)

    return None


def _get_primary_frame(state: AgentState) -> pd.DataFrame:
    datasets = state.get("datasets", {})
    primary_key = DatasetRegistry.table_name(state["dataset_id"])
    if primary_key in datasets:
        return datasets[primary_key]
    if datasets:
        return next(iter(datasets.values()))
    return pd.DataFrame()


def classify_intent(state: AgentState) -> dict[str, Any]:
    """Classify the user message into an analytical intent."""
    msg = _extract_last_message(state).lower()

    if any(w in msg for w in ("plot", "chart", "graph", "visualize", "trend chart", "histogram", "bar chart")):
        intent = "visualization"
    elif any(w in msg for w in ("anomal", "outlier")):
        intent = "anomaly"
    elif any(w in msg for w in ("profile", "null", "missing", "duplicate", "schema", "column info")):
        intent = "profiling"
    elif any(w in msg for w in ("python", "pandas", "series", "dataframe", "filter", "head")):
        intent = "computation"
    else:
        intent = "query"

    return {"intent": intent}


def select_tool(state: AgentState) -> dict[str, Any]:
    """Select the tool and generate its invocation arguments."""
    intent = state.get("intent", "query")
    error = state.get("error")
    msg = _extract_last_message(state)
    history_text = _format_conversation_history(state)
    primary_frame = _get_primary_frame(state)
    datasets = state.get("datasets", {})
    primary_table = DatasetRegistry.table_name(state["dataset_id"])

    if _is_conversational_followup(msg, history_text):
        return {
            "tool": "conversational",
            "tool_args": {
                "reasoning": "Answered follow-up using prior conversation context.",
                "confidence": 0.9,
            },
        }

    # If Gemini or Groq API key is available, use LLM for tool selection and argument formulation
    if settings.gemini_api_key or settings.groq_api_key:
        error_feedback = ""
        if error:
            error_feedback = (
                f"\n[ATTENTION: Previous tool execution failed with error: '{error}'. "
                "Analyze this error carefully, inspect the schema below, and fix the query/arguments.]\n"
            )

        system = (
            "You are a Senior Strategic Data Analyst writing DuckDB SQL or Pandas queries to answer business questions.\n"
            "Inspect the schema and conversation history carefully before writing SQL.\n"
            "NEVER select raw unaggregated rows (`SELECT * ... LIMIT 10`) unless the user explicitly asks for sample rows.\n"
            "Instead, write aggregated SQL (GROUP BY, SUM, AVG, COUNT, CASE WHEN) that directly answers the question.\n"
            "Return valid JSON only with these exact keys: tool, sql, pandas, chart_type, x, y, reasoning, confidence.\n\n"
            "## Tool Selection Rules:\n"
            "- 'sql': For metrics, aggregations, comparisons, rankings, time-series, and counts.\n"
            "- 'pandas': For complex pandas expressions.\n"
            "- 'chart': When user asks to plot, chart, or visualize.\n"
            "- 'profile': For dataset structural inquiries (rows, columns, nulls, duplicates).\n"
            "- 'anomaly': For outlier/anomaly detection.\n"
            "- 'statistics': For general descriptive statistics.\n"
            "- 'conversational': ONLY if the question is a pure clarification/simplification of the previous answer.\n"
            f"{error_feedback}"
        )

        schema_payload = state.get("schema")
        if not schema_payload and not primary_frame.empty:
            schema_payload = [{
                "table": primary_table,
                "rows": len(primary_frame),
                "columns": [{"name": str(c), "dtype": str(primary_frame[c].dtype)} for c in primary_frame.columns],
            }]

        history_block = f"<conversation_history>\n{history_text}\n</conversation_history>\n" if history_text else ""
        prompt = (
            f"{system}\n"
            f"Primary DuckDB table: {primary_table}\n"
            f"<schema>{json.dumps(schema_payload or {})}</schema>\n"
            f"{history_block}"
            f"<question>{msg}</question>"
        )

        plan = _call_llm_json(prompt)
        if isinstance(plan, dict):
            chosen_tool = plan.get("tool", "sql")
            tool_args = {
                "sql": plan.get("sql", f"SELECT * FROM {primary_table} LIMIT 10"),
                "code": plan.get("pandas", "df.head(10)"),
                "chart_type": plan.get("chart_type", "bar"),
                "x": plan.get("x", ""),
                "y": plan.get("y", None),
                "reasoning": plan.get("reasoning", f"Selected {chosen_tool} tool."),
                "confidence": plan.get("confidence", 0.85),
            }
            return {"tool": chosen_tool, "tool_args": tool_args}
        logger.warning("Both Gemini and Groq tool selection failed, using rule-based selection.")

    # Deterministic fallback tool selection (used when offline or if LLM encounters issues)
    cols = list(primary_frame.columns)
    if intent == "visualization":
        x_col = cols[0] if cols else "x"
        y_col = cols[1] if len(cols) > 1 else None
        return {
            "tool": "chart",
            "tool_args": {"chart_type": "bar", "x": x_col, "y": y_col, "sql": f"SELECT * FROM {primary_table} LIMIT 50"}
        }
    elif intent == "anomaly":
        return {"tool": "anomaly", "tool_args": {}}
    elif intent == "profiling":
        return {"tool": "profile", "tool_args": {}}
    elif intent == "computation":
        return {"tool": "pandas", "tool_args": {"code": "df.head(10)"}}
    else:
        return {
            "tool": "sql",
            "tool_args": {"sql": f"SELECT * FROM {primary_table} LIMIT 10"}
        }


def execute_tool(state: AgentState) -> dict[str, Any]:
    """Execute the chosen tool deterministically."""
    tool = state.get("tool", "sql")
    args = state.get("tool_args", {})
    primary_frame = _get_primary_frame(state)
    datasets = state.get("datasets", {})
    primary_id = state["dataset_id"]

    try:
        if tool == "sql":
            query = args.get("sql", "")
            if not query:
                raise ValueError("No SQL query provided for sql tool execution.")
            clean_query, rows = sql_tool.run(datasets, query)
            result = {"sql": clean_query, "rows": rows}

        elif tool == "pandas":
            code = args.get("code", "")
            if not code:
                raise ValueError("No pandas code provided for pandas tool execution.")
            rows = PandasTool().run(primary_frame, code)
            result = {"code": code, "rows": rows}

        elif tool == "chart":
            chart_type = args.get("chart_type", "bar")
            x = args.get("x", "")
            y = args.get("y", None)
            chart_spec = ChartFactory().create(primary_frame, chart_type, x, y)
            result = {"chart": chart_spec}

        elif tool == "profile":
            profile_data = ProfileService().profile(primary_id, primary_frame).model_dump()
            result = {"profile": profile_data}

        elif tool == "anomaly":
            anomalies = AnomalyService().detect(primary_frame)
            result = {"anomalies": anomalies}

        elif tool == "conversational":
            result = {"conversational": True}

        else:
            # Descriptive statistics
            num = primary_frame.select_dtypes(include="number")
            desc = num.mean().to_dict() if not num.empty else {}
            result = {"statistics": desc}

        return {"tool_result": result, "error": None}

    except Exception as exc:
        logger.info("Tool %s failed with error: %s", tool, exc)
        return {"error": str(exc), "tool_result": None, "retries": state.get("retries", 0) + 1}


def validate_result(state: AgentState) -> Literal["select_tool", "synthesize_answer", "fallback_deterministic"]:
    """Conditional edge validating the tool outcome and deciding on retries or fallbacks."""
    error = state.get("error")
    retries = state.get("retries", 0)

    if error:
        if retries < 2:
            state["retries"] = retries + 1
            logger.info("Validation failed: retrying (attempt %d of 2) with error: %s", state["retries"], error)
            return "select_tool"
        logger.warning("Validation failed: retries exhausted after %d attempts. Triggering deterministic fallback.", retries)
        return "fallback_deterministic"

    return "synthesize_answer"


def synthesize_answer(state: AgentState) -> dict[str, Any]:
    """Format successful tool results into an AnalysisResponse."""
    from app.agents.planner import _build_chart_from_rows

    tool = state.get("tool", "unknown")
    result = state.get("tool_result", {})
    args = state.get("tool_args", {})
    retries = state.get("retries", 0)

    reasoning = args.get("reasoning", f"Executed {tool} successfully with validated result.")
    confidence = float(args.get("confidence", 0.9))

    rows = result.get("rows") if isinstance(result, dict) else None
    chart = result.get("chart") if isinstance(result, dict) else None

    # Auto-generate chart from SQL / Pandas result rows if none was explicitly requested
    if chart is None and rows and isinstance(rows, list) and len(rows) > 0 and len(rows[0]) >= 2:
        chart_type = args.get("chart_type", "bar")
        chart = _build_chart_from_rows(rows, chart_type, x_hint=args.get("x"), y_hint=args.get("y"))

    msg = _extract_last_message(state)
    history_text = _format_conversation_history(state)
    primary_frame = _get_primary_frame(state)
    col_names = [str(c) for c in primary_frame.columns] if not primary_frame.empty else []

    answer = ""
    if settings.gemini_api_key or settings.groq_api_key:
        sql_or_code = (
            result.get("sql") or result.get("code")
            if isinstance(result, dict)
            else None
        )
        sample_rows = rows[:20] if isinstance(rows, list) else None
        extra_context = ""
        if tool == "conversational":
            extra_context = (
                "The user is asking a follow-up question about the previous response in <conversation_history>. "
                "Rewrite or clarify the previous insight in simple, plain English without inventing new numbers."
            )
        elif sample_rows is not None:
            extra_context = (
                f"Executed `{sql_or_code or tool}` and got {len(rows)} row(s). "
                f"Sample/Result rows:\n{json.dumps(sample_rows, default=str)}"
            )
        elif isinstance(result, dict):
            extra_context = f"Tool `{tool}` output:\n{json.dumps(result, default=str)[:2500]}"

        synth_prompt = (
            "You are a helpful, plain-spoken Data Analyst talking directly to a business owner.\n"
            "Write a clear, natural, conversational answer in clean Markdown.\n"
            "Guidelines:\n"
            "- Answer the question directly right in the first sentence—do NOT use rigid templates like 'Senior Analyst Verdict: CRITICAL', 'Key Takeaway:', 'Supporting Evidence:', or 'Recommended Actions:'.\n"
            "- Use simple, everyday English with no corporate or statistical jargon (avoid phrases like 'strategic intervention', 'peer average variance', 'CRITICAL', or 'AT_RISK').\n"
            "- Present numbers clearly with concise bullet points so they are easy to scan.\n"
            "- If the user asks about a metric (e.g., profit margin, cost, COGS) that is NOT in the dataset columns, "
            "simply mention that the column isn't in the file and share the closest available numbers.\n"
            "- Optionally end with one short, natural follow-up question if it helps them explore further.\n"
            "- Never dump raw unformatted database rows.\n\n"
            f"<dataset_columns>{json.dumps(col_names)}</dataset_columns>\n"
            + (f"<conversation_history>\n{history_text}\n</conversation_history>\n" if history_text else "")
            + f"<question>{msg}</question>\n"
            + f"<tool_output>\n{extra_context}\n</tool_output>"
        )
        answer = _call_llm_text(synth_prompt) or ""

    # Deterministic fallback formatting if both LLMs are unavailable
    if not answer:
        raw_answer = str(args.get("answer") or "")
        if raw_answer and "Analysis executed" not in raw_answer and "Analysis completed" not in raw_answer:
            answer = raw_answer
        elif rows and isinstance(rows, list) and len(rows) > 0:
            lines = []
            for r in rows[:8]:
                row_str = ", ".join(f"{k}: **{v}**" for k, v in r.items())
                lines.append(f"- {row_str}")
            summary_text = "\n".join(lines)
            answer = f"Found **{len(rows)}** records matching your query:\n\n{summary_text}"
        else:
            answer = f"Analysis completed successfully using {tool}."

    final_resp = AnalysisResponse(
        answer=answer,
        reasoning=reasoning,
        confidence=confidence,
        generated_sql=result.get("sql") if isinstance(result, dict) else None,
        generated_pandas=result.get("code") if isinstance(result, dict) else None,
        chart=chart,
        anomalies=result.get("anomalies", []) if isinstance(result, dict) else [],
        metadata={
            "tool": tool,
            "planner": "langgraph",
            "retries": retries,
            "rows": rows,
            "profile": result.get("profile") if isinstance(result, dict) else None,
        },
    )
    return {"final_answer": final_resp.model_dump()}


def fallback_deterministic(state: AgentState) -> dict[str, Any]:
    """Circuit-breaker deterministic fallback."""
    from app.agents.planner import PlannerAgent
    primary_frame = _get_primary_frame(state)
    msg = _extract_last_message(state)
    dataset_id = state.get("dataset_id", "")

    fallback_agent = PlannerAgent()
    resp = fallback_agent.respond(dataset_id, primary_frame, msg)
    resp.metadata["planner_fallback"] = "langgraph_retry_exhausted"
    resp.metadata["last_error"] = state.get("error")
    resp.metadata["retries"] = state.get("retries", 0)

    return {"final_answer": resp.model_dump()}


def create_agent_graph():
    """Build and compile the LangGraph workflow."""
    workflow = StateGraph(AgentState)

    workflow.add_node("classify_intent", classify_intent)
    workflow.add_node("select_tool", select_tool)
    workflow.add_node("execute_tool", execute_tool)
    workflow.add_node("synthesize_answer", synthesize_answer)
    workflow.add_node("fallback_deterministic", fallback_deterministic)

    workflow.set_entry_point("classify_intent")
    workflow.add_edge("classify_intent", "select_tool")
    workflow.add_edge("select_tool", "execute_tool")

    workflow.add_conditional_edges(
        "execute_tool",
        validate_result,
        {
            "select_tool": "select_tool",
            "synthesize_answer": "synthesize_answer",
            "fallback_deterministic": "fallback_deterministic",
        },
    )

    workflow.add_edge("synthesize_answer", END)
    workflow.add_edge("fallback_deterministic", END)

    return workflow.compile()
