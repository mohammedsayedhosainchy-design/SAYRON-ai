"""Deterministic, zero-API-call task classifier for Stage 6 Intelligent Model Router."""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.modules.core_brain.context import estimate_tokens
from app.modules.model_router.types import TaskCategory, TaskClassification, TaskComplexity

_AUTOMATION_PATTERNS = re.compile(
    r"\b(open (?:my )?(?:browser|app|folder|file)|click|type into|automate|automation|workflow|webhook|cron|schedule|"
    r"control (?:my )?(?:mouse|keyboard|screen|pc|desktop)|take a screenshot|move files|delete files on my pc|"
    r"crm|invoice workflow|lead pipeline|agent mode|step-by-step execution plan|run on windows)\b",
    re.IGNORECASE,
)

_IMAGE_PATTERNS = re.compile(
    r"\b(image|images|photo|picture|poster|logo|thumbnail|banner|icon|graphic design|illustration|"
    r"storyboard|blender|3d render|color palette|visual layout|resize image|crop image|meme|flyer)\b",
    re.IGNORECASE,
)

_DOCUMENT_PATTERNS = re.compile(
    r"\b(pdf|docx|word doc|spreadsheet|excel|csv|xlsx|pptx|slides|contract|resume|cv|invoice|receipt|"
    r"parse (?:this|the) (?:file|doc|document|csv|pdf)|extract (?:data|fields|text|table)|"
    r"summarize (?:this|the) (?:document|pdf|report|contract|file))\b",
    re.IGNORECASE,
)

_CODING_PATTERNS = re.compile(
    r"(```|\b(code|coding|python|typescript|javascript|tsx|jsx|react|vite|tauri|rust|fastapi|flask|django|"
    r"sql|sqlite|postgres|bug|debug|debugging|error|exception|traceback|stack ?trace|function|class|method|"
    r"api|endpoint|refactor|unit ?test|pytest|unittest|git|regex|html|css|tailwind|script|powershell|bash|compile|build)\b)",
    re.IGNORECASE,
)

_REASONING_PATTERNS = re.compile(
    r"\b(prove|proof|theorem|equation|math|calculate|solve|logic puzzle|riddle|probability|algorithm|"
    r"time complexity|space complexity|big[- ]?o|root cause|trade[- ]?offs?|architecture decision|"
    r"step by step|reason through|deduce|paradox|optimize|optimization|debug why|why does .* fail)\b",
    re.IGNORECASE,
)

_RESEARCH_PATTERNS = re.compile(
    r"\b(research|compare|comparison|sources?|citations?|latest|current|news|market|study|benchmark|"
    r"analyze|analysis|pros and cons|deep dive|verify|fact ?check|literature|competitor|pricing report|trends?)\b",
    re.IGNORECASE,
)

_WRITING_PATTERNS = re.compile(
    r"\b(write|draft|rewrite|proofread|blog|article|essay|caption|social post|copywriting|script|"
    r"reply|email|headline|tagline|translate|translation|polish|tone|proposal text|newsletter|story)\b",
    re.IGNORECASE,
)

_PRIVACY_PATTERNS = re.compile(
    r"\b(confidential|private|secret|nda|password|salary|bank|tax|ssn|medical|client contract|proprietary)\b",
    re.IGNORECASE,
)

_FOCUS_TO_CATEGORY: dict[str, TaskCategory] = {
    "coding": "coding_debugging",
    "research": "research_analysis",
    "business": "automation_agent",
    "writing": "writing_content",
    "general": "general_conversation",
}


def classify_task(
    text: str,
    *,
    agent_mode: bool = False,
    has_attachments: bool = False,
    attachment_kinds: Sequence[str] | None = None,
    attachment_names: Sequence[str] | None = None,
    focus_category: str | None = None,
    context_tokens: int | None = None,
) -> TaskClassification:
    """Classify a user prompt into one of the 8 Stage 6 routing categories without an AI call."""
    cleaned = text.strip()
    compact = " ".join(cleaned.split())
    kinds = {str(k).strip().lower() for k in (attachment_kinds or []) if str(k).strip()}
    names_text = " ".join(str(n).strip().lower() for n in (attachment_names or []) if str(n).strip())

    has_image_att = "image" in kinds or bool(
        re.search(r"\.(png|jpe?g|webp|gif|bmp|svg)\b", names_text)
    )
    has_doc_att = "document" in kinds or bool(
        re.search(r"\.(pdf|docx?|txt|md|csv|xlsx?|pptx?|json)\b", names_text)
    )

    estimated = (
        context_tokens
        if context_tokens is not None and context_tokens >= 0
        else estimate_tokens(compact) + (600 if has_doc_att else 0) + (350 if has_image_att else 0)
    )
    privacy_sensitive = bool(_PRIVACY_PATTERNS.search(compact))

    category: TaskCategory
    confidence: float
    rationale: str

    if agent_mode or _AUTOMATION_PATTERNS.search(compact):
        category = "automation_agent"
        confidence = 0.90 if agent_mode else 0.84
        rationale = (
            "Agent Mode is active."
            if agent_mode
            else "Matched automation, workflow, or desktop-agent keywords."
        )
    elif has_image_att or _IMAGE_PATTERNS.search(compact):
        category = "image_tasks"
        confidence = 0.88 if has_image_att else 0.79
        rationale = (
            "Message includes image attachment(s)."
            if has_image_att
            else "Matched image, design, or visual generation keywords."
        )
    elif has_doc_att or (has_attachments and not cleaned) or _DOCUMENT_PATTERNS.search(compact):
        category = "document_processing"
        confidence = 0.86 if has_doc_att else 0.80
        rationale = (
            "Message includes document attachment(s)."
            if has_doc_att
            else "Matched document parsing, extraction, or summarization keywords."
        )
    elif _CODING_PATTERNS.search(compact):
        category = "coding_debugging"
        confidence = 0.87
        rationale = "Matched programming, code block, or debugging keywords."
    elif _REASONING_PATTERNS.search(compact):
        category = "reasoning_problem_solving"
        confidence = 0.82
        rationale = "Matched analytical reasoning, math, or architecture problem-solving keywords."
    elif _RESEARCH_PATTERNS.search(compact):
        category = "research_analysis"
        confidence = 0.80
        rationale = "Matched research, comparison, or benchmark analysis keywords."
    elif _WRITING_PATTERNS.search(compact):
        category = "writing_content"
        confidence = 0.77
        rationale = "Matched writing, drafting, translation, or editing keywords."
    elif focus_category and focus_category.strip().lower() in _FOCUS_TO_CATEGORY:
        category = _FOCUS_TO_CATEGORY[focus_category.strip().lower()]
        confidence = 0.70
        rationale = f"Aligned with active Focus Mode workspace ({focus_category})."
    else:
        category = "general_conversation"
        confidence = 0.68
        rationale = "General conversational request."

    needs_coding = category == "coding_debugging"
    needs_vision_or_image = category == "image_tasks"
    needs_document_context = category == "document_processing" or has_doc_att
    needs_agent_planning = agent_mode or category == "automation_agent"
    needs_reasoning = (
        needs_agent_planning
        or category in {"coding_debugging", "reasoning_problem_solving", "research_analysis"}
        or len(compact) > 360
        or estimated > 1800
    )

    word_count = len(compact.split())
    if (
        agent_mode
        or word_count >= 90
        or estimated >= 2200
        or (
            category in {"coding_debugging", "reasoning_problem_solving", "research_analysis", "automation_agent"}
            and word_count >= 25
        )
        or (has_doc_att and word_count >= 18)
    ):
        complexity: TaskComplexity = "complex"
    elif (
        category in {"coding_debugging", "reasoning_problem_solving", "research_analysis", "document_processing"}
        or word_count >= 24
        or has_attachments
    ):
        complexity = "moderate"
    else:
        complexity = "simple"

    return TaskClassification(
        category=category,
        confidence=confidence,
        complexity=complexity,
        rationale=rationale,
        estimated_tokens=estimated,
        privacy_sensitive=privacy_sensitive,
        needs_coding=needs_coding,
        needs_reasoning=needs_reasoning,
        needs_vision_or_image=needs_vision_or_image,
        needs_document_context=needs_document_context,
        needs_agent_planning=needs_agent_planning,
    )
