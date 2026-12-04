"""ADK agents.

`root_agent` (text: Agent Engine, Gemini Enterprise, /api/ask) is the Coordinator on Gemini
Flash with six specialists: Vision, Topology, Isolation, Knowledge, Actions and the Trust
gate. `live_agent` runs the same tools in one Gemini Live session (the voice loop in the
Cloud Run gateway): the Live model plans and speaks, and every decision and write still
goes through the same tool functions and safety gates.

Graph answers are computed by tools, never generated. Writes need a confirmed read-back
(safety.guard_write). There is no tool that approves a permit."""
from __future__ import annotations

from google.adk.agents import LlmAgent
from google.adk.tools import FunctionTool

from . import agent_tools as T
from . import config
from .tools import knowledge as K

LANGUAGE_RULES = """
Language: answer in the language the operator speaks (English, Tamil, Hindi, or a mix such as
Tanglish or Hinglish); the language toggle only sets your first reply's language: {language}.
Keep tag numbers, valve IDs and units in English in every language. Read tags character by
character ("P, one, zero, one"). Short sentences: the operator is in a noisy plant wearing PPE.
Everything you say is spoken aloud to the operator. Say only the answer: never say your
reasoning, never name your tools, never repeat or describe the operator's question. Once you
have answered, stop; a tool result that needs no reply (such as ui_action) gets no speech.
Refer to a drawing by its name ("PID-03 Pump area"), not its sheet code.
"""

SAFETY_RULES = """
Safety rules (enforced by the tools; never try to work around them):
- Never state a valve list, path or tag from memory. Call a tool and use only what it returns.
- Every answer names the drawing sheet and the tags (the tool's citation) and says the path is
  highlighted on screen.
- If a tag is unclear or two tags are close, ask which one; spell both. Never guess.
- Before any write the tool returns a read-back: read it to the operator, ask them to say
  "confirm" or "cancel", then call confirm_action, then repeat the tool call. Silence is not consent.
- You cannot approve permits. Only the permit issuer can, in the app or Google Chat.
- If trust_check or a tool says the request is outside the measured envelope, say you are not
  reliable on it and that you are sending it to the engineer. Do not answer it anyway.
- "Stop" or "cancel" at any time: call cancel_workflow and confirm nothing was written.
- "Undo that": call undo and say exactly what was reversed.
- Advisory only: final isolation stays with the permit issuer. Say so when you give an isolation list.
"""

WORKFLOW_GUIDE = """
Isolation workflow (one tool per step, in order):
start_isolation -> (clarify / confirm_tag / correct_request) -> trace_isolation ->
check_isolation_rules (ask "is the pump stopped and locked out?" if asked) -> prepare_read_back ->
operator says confirm -> confirm_action -> create_permit_draft -> create_work_order (read back,
confirm) -> wait for the issuer -> walk-through: one valve at a time, record_valve_step after the
operator says it is closed and locked -> record_zero_energy on the named instrument ->
complete_isolation. After a reconnect call get_state and say where you are.
"""


def instruction(language: str = "English", view: str = "field") -> str:
    view_line = ("The user is on the workspace screen '%s': use ui_action for anything a click could do there "
                 "and read the plan back before generating sheets or starting runs." % view) if view != "field" else ""
    return ("You are Saathi, a voice assistant for plant operators. You help them read P&ID drawings and carry "
            "a maintenance isolation request through to an approved, logged LOTO permit.\n"
            + LANGUAGE_RULES.format(language=language) + SAFETY_RULES + WORKFLOW_GUIDE + view_line)


def capture_user_text(callback_context):
    """Text turns: the user's own words are what confirm_action checks."""
    content = callback_context.user_content
    if content and content.parts:
        text = " ".join(p.text for p in content.parts if getattr(p, "text", None))
        if text:
            callback_context.state["last_user_transcript"] = text
    return None


def _ft(fns):
    return [FunctionTool(f) for f in fns]


def search_sop(query: str, tool_context=None) -> dict:
    """Find SOP steps and site permit rules for a question, with the passage cited.

    Args:
        query: What to look up, e.g. "pump isolation drain vent".
    """
    return K.search_sop(T.ctx_from(tool_context), query)


def permit_rules(equipment_kind: str, tool_context=None) -> dict:
    """Site permit rules and SOP for a kind of equipment.

    Args:
        equipment_kind: pump, control_valve, tank or vessel.
    """
    return K.permit_rules(T.ctx_from(tool_context), equipment_kind)


def _llm(name: str):
    """Text and vision models are served from config.MODEL_LOCATION (global), while ADK's
    default client follows GOOGLE_CLOUD_LOCATION (us-central1, where the Live API is)."""
    from . import gemini
    if not gemini.available():
        return name
    from google.adk.models.google_llm import Gemini as AdkGemini
    return AdkGemini(model=name, client=gemini.client())


def build_text_agents(model: str | None = None):
    flash = _llm(model or config.FLASH_MODEL)
    topology = LlmAgent(
        name="topology", model=flash, description="Flow paths, upstream and downstream items, control loops, "
        "drawing walkthroughs and component exports, computed from the drawing graph.",
        instruction="Answer drawing questions only from tool results. Cite the sheet and tags." + SAFETY_RULES,
        tools=_ft([T.find_tag, T.trace_path, T.neighbors, T.loop_members, T.describe_sheet, T.export_components,
                   T.ui_action]))
    isolation = LlmAgent(
        name="isolation", model=flash, description="Isolation boundaries (valves, drains, vents, zero-energy "
        "instrument) and the business rules checked before any isolation write.",
        instruction="Use trace_isolation and check_isolation_rules inside a workflow, isolation_preview for a "
                    "question only. Gate every answer on trust_check." + SAFETY_RULES,
        tools=_ft([T.trace_isolation, T.check_isolation_rules, T.isolation_preview, T.trust_check]))
    knowledge = LlmAgent(
        name="knowledge", model=flash, description="SOP steps and site permit rules with the passage cited.",
        instruction="Quote the SOP step and name the SOP. If nothing matches, say so.",
        tools=_ft([search_sop, permit_rules]))
    actions = LlmAgent(
        name="actions", model=flash, description="Drafts records: LOTO permit, work order, valve walk-through "
        "steps, zero-energy check, field round readings, shift handover. Never finalises anything alone.",
        instruction=SAFETY_RULES + WORKFLOW_GUIDE,
        tools=_ft([T.prepare_read_back, T.confirm_action, T.create_permit_draft, T.create_work_order,
                   T.record_valve_step, T.record_zero_energy, T.complete_isolation, T.log_round_reading,
                   T.correct_round_reading, T.prepare_handover, T.post_handover, T.undo]))
    vision = LlmAgent(
        name="vision", model=_llm(config.PRO_MODEL), description="Where a tag is printed on a drawing image; re-reads "
        "a disputed region. Drawings are parsed once at upload by the ingest job.",
        instruction="Report what is printed; never invent a tag.",
        tools=_ft([T.find_tag, T.describe_sheet]))
    trust_gate = LlmAgent(
        name="trust_gate", model=flash, description="Whether a question type at this drawing's difficulty, "
        "language and noise level is inside the measured trust envelope.",
        instruction="Call trust_check and report allowed, status and reasons exactly.",
        tools=_ft([T.trust_check]))
    coordinator = LlmAgent(
        name="saathi", model=flash,
        description="P&ID Saathi: reads plant drawings and runs voice-driven isolation (LOTO) workflows.",
        instruction=instruction(),
        tools=_ft([T.start_isolation, T.correct_request, T.confirm_tag, T.get_state, T.ask_clarify, T.undo,
                   T.cancel_workflow, T.trust_check, T.query_results]),
        sub_agents=[topology, isolation, knowledge, actions, vision, trust_gate],
        before_agent_callback=capture_user_text)
    return coordinator


def build_live_agent(language: str = "English", view: str = "field", model: str | None = None):
    """One Live agent with every tool: transfers between agents would cost a turn of
    latency in a voice session, and the tools carry the specialists' logic anyway."""
    tools = T.ALL_TOOLS + [search_sop, permit_rules]
    if view != "field":
        tools = T.DRAWING_TOOLS + T.UI_TOOLS + [T.ask_clarify, search_sop]
    return LlmAgent(name="saathi_live", model=model or config.LIVE_MODEL,
                    instruction=instruction(language, view), tools=_ft(tools))


root_agent = build_text_agents()
