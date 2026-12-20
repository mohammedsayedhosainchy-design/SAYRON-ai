"""Deterministic Stage 4 intent classifier and structured task description builder."""

from __future__ import annotations

import re

from app.modules.core_brain.types import IntentCategory, IntentResult, TaskDescription

_EXPLANATORY_QUESTION_RE = re.compile(
    r"^\s*(?:how (?:do|can|to)|what (?:is|are)|why (?:is|does|do)|explain|tell me about|can you explain|tutorial on|guide to|কিভাবে|কীভাবে)\b",
    re.IGNORECASE,
)
_CODING_PATTERNS = re.compile(
    r"\b(code|python|typescript|javascript|react|tauri|rust|fastapi|sql|sqlite|bug|debug|error|exception|stack ?trace|function|class|api|endpoint|refactor|unit ?test|pytest|git|regex|html|css|script|powershell|bash)\b",
    re.IGNORECASE,
)
_RESEARCH_PATTERNS = re.compile(
    r"\b(research|compare|comparison|sources?|citations?|latest|current|news|market|study|benchmark|analyze|analysis|pros and cons|deep dive|verify|fact ?check|search (?:the )?(?:web|google|internet|online)|look up)\b",
    re.IGNORECASE,
)
_COMPUTER_PATTERNS = re.compile(
    r"\b(open (?:my )?(?:browser|chrome|edge|firefox|notepad|calculator|calc|explorer|vscode|app|folder|file|settings)|"
    r"launch (?:my )?(?:browser|chrome|edge|notepad|calculator|app)|"
    r"close (?:my )?(?:browser|chrome|edge|notepad|window|app)|"
    r"click|type into|automate (?:my )?(?:desktop|pc|computer|windows)|"
    r"control (?:my )?(?:mouse|keyboard|screen)|take a screenshot|capture screen|"
    r"move files|organize (?:my )?downloads?(?: folder)?|delete files on my pc|"
    r"ক্রোম খোলো|নোটপ্যাড খোলো|স্ক্রিনশট নাও)\b",
    re.IGNORECASE,
)
_FILE_PATTERNS = re.compile(
    r"\b(find (?:my )?(?:pdf|doc|docx|xlsx|excel|csv|pptx|file|document)|search (?:my )?(?:files|documents|pdf)|read (?:this|my) (?:pdf|doc|docx|file|document)|compare (?:these )?(?:files|documents)|summarize (?:this|my) (?:pdf|doc|docx|document|file))\b",
    re.IGNORECASE,
)
_BUSINESS_PATTERNS = re.compile(
    r"\b(client|invoice|proposal|agency|osbd|campaign|workflow|automation|webhook|crm|email sequence|lead|onboarding|kpi|roadmap|sop|meeting notes|schedule|create a workflow)\b",
    re.IGNORECASE,
)
_MEDIA_PATTERNS = re.compile(
    r"\b(video|ffmpeg|edit reel|thumbnail|blender|3d render|poster|logo|graphic design|storyboard|audio edit|voiceover|summarize (?:this|my) video|transcribe (?:this|my) audio)\b",
    re.IGNORECASE,
)
_WRITING_PATTERNS = re.compile(
    r"\b(write|draft|rewrite|proofread|summarize|summary|blog|caption|post|script|reply|email|headline|translate|polish|লিখো|ইমেইল)\b",
    re.IGNORECASE,
)
_PRIVACY_PATTERNS = re.compile(
    r"\b(confidential|private|secret|nda|password|salary|bank|tax|ssn|medical|client contract|proprietary)\b",
    re.IGNORECASE,
)


def classify_intent(text: str, *, has_attachments: bool = False) -> IntentResult:
    """Classify the user's message deterministically without an extra model call.

    Explanatory questions ('how do I open Chrome?') never falsely trigger computer_control.
    """
    cleaned = text.strip()
    if not cleaned and has_attachments:
        return IntentResult(
            category="file_analysis",
            confidence=0.85,
            rationale="Message contains attached file(s) with no prompt text.",
        )

    is_question = bool(_EXPLANATORY_QUESTION_RE.search(cleaned))

    if not is_question and _COMPUTER_PATTERNS.search(cleaned):
        return IntentResult(
            category="computer_control",
            confidence=0.84,
            rationale="Matched explicit desktop/browser computer-control command.",
        )
    if _CODING_PATTERNS.search(cleaned):
        return IntentResult(
            category="coding",
            confidence=0.84,
            rationale="Matched software development or debugging keywords.",
        )
    if _MEDIA_PATTERNS.search(cleaned):
        return IntentResult(
            category="creative_media",
            confidence=0.8,
            rationale="Matched video, audio, image, or 3D studio keywords.",
        )
    if _FILE_PATTERNS.search(cleaned):
        return IntentResult(
            category="file_analysis",
            confidence=0.82,
            rationale="Matched file or document search/analysis request.",
        )
    if _RESEARCH_PATTERNS.search(cleaned):
        return IntentResult(
            category="research",
            confidence=0.78,
            rationale="Matched research, web search, comparison, or analysis keywords.",
        )
    if _BUSINESS_PATTERNS.search(cleaned):
        return IntentResult(
            category="business_automation",
            confidence=0.76,
            rationale="Matched agency/business workflow keywords.",
        )
    if has_attachments:
        return IntentResult(
            category="file_analysis",
            confidence=0.72,
            rationale="Message includes attached file metadata.",
        )
    if _WRITING_PATTERNS.search(cleaned):
        return IntentResult(
            category="writing",
            confidence=0.76,
            rationale="Matched writing, drafting, or summarization keywords.",
        )
    return IntentResult(
        category="general_chat",
        confidence=0.65,
        rationale="General conversation request.",
    )


def build_task_description(
    user_text: str,
    *,
    agent_mode: bool = False,
    has_attachments: bool = False,
) -> TaskDescription:
    """Prepare a structured task description for orchestration and later Stage 6 routing."""
    intent = classify_intent(user_text, has_attachments=has_attachments)
    category: IntentCategory = intent.category
    compact = " ".join(user_text.strip().split())
    summary = compact[:140] + ("…" if len(compact) > 140 else "")
    if not summary and has_attachments:
        summary = "Review attached file metadata."

    needs_coding = category == "coding"
    needs_reasoning = agent_mode or category in {"coding", "research", "computer_control"} or len(compact) > 360
    needs_future_tools = category in {"computer_control", "creative_media", "file_analysis"} or (
        category == "research" and bool(re.search(r"\b(latest|today|live|current)\b", compact, re.IGNORECASE))
    )
    privacy_sensitive = bool(_PRIVACY_PATTERNS.search(compact))

    if needs_reasoning or agent_mode:
        thinking: str = "high"
    elif category in {"general_chat", "writing"} and len(compact) < 120:
        thinking = "low"
    else:
        thinking = "medium"

    return TaskDescription(
        intent=category,
        summary=summary,
        needs_reasoning=needs_reasoning,
        needs_coding=needs_coding,
        needs_future_tools=needs_future_tools,
        privacy_sensitive=privacy_sensitive,
        agent_mode=agent_mode,
        suggested_thinking_level=thinking,  # type: ignore[arg-type]
    )
