"""Truthful registry of all 18 planned SAYRON system modules."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ModuleDescriptor:
    id: str
    order: int
    name: str
    package: str
    target_stage: int
    status: str  # "active" | "foundation_ready" | "planned"
    summary: str


MODULES: tuple[ModuleDescriptor, ...] = (
    ModuleDescriptor("core_brain", 1, "Core AI Brain and Orchestrator", "app.modules.core_brain", 4, "active", "Stage 4 active: identity, intent classifier, context manager, provider-independent adapters, streaming chat, and error/cancel handling."),
    ModuleDescriptor("multi_model", 2, "Multi-Model AI Integration", "app.modules.multi_model", 5, "active", "Stage 5 active: Gemini, Groq, OpenRouter, DeepSeek, Qwen, Ollama, custom OpenAI-compatible endpoints, OS keyring credentials, model registry, and connection tests."),
    ModuleDescriptor("model_router", 3, "Intelligent Model Router", "app.modules.model_router", 6, "active", "Stage 6 active: capability-based free-first model selection, health monitoring, fallbacks, and paid-API approval gate."),
    ModuleDescriptor("computer_operator", 4, "Computer Operator", "app.modules.computer_operator", 8, "active", "Stage 8 active: permission-gated Windows app/window/screen/mouse/keyboard/browser/file automation with Emergency Stop and Privacy Session isolation."),
    ModuleDescriptor("agent_mode", 5, "Autonomous Agent Mode", "app.modules.autonomous_agent", 9, "active", "Stage 9 active: controlled planning, dependency ordering, safe parallel waves, action-bound human approval, bounded retries, verification, replanning, Privacy Session isolation, and Emergency Stop."),
    ModuleDescriptor("browser_automation", 6, "Browser Automation Engine", "app.modules.browser_automation", 10, "active", "Stage 10 active: Chromium session management, navigation, DOM inspection, element interactions, prompt-injection defense, download safety, action-bound human approval, and Privacy Session isolation."),
    ModuleDescriptor("video_studio", 7, "Video Editing Studio", "app.modules.media_studio", 12, "active", "Stage 12 active: real FFmpeg/FFprobe video analysis, thumbnails, frame extraction, scene detection, audio extraction, trim, convert, compress, and SRT/VTT subtitles."),
    ModuleDescriptor("image_studio", 8, "Image and Graphic Design Studio", "app.modules.media_studio", 12, "active", "Stage 12 active: real FFmpeg image resize, crop, convert, compress, enhance, metadata inspection, optional OCR/rembg, and free-first AI generation adapters."),
    ModuleDescriptor("blender_3d", 9, "Blender and 3D Agent", "app.modules.blender_3d", 13, "planned", "Headless Blender Python automation and render management."),
    ModuleDescriptor("coding_agent", 10, "Coding and Development Agent", "app.modules.coding_agent", 10, "planned", "Project code reading, editing, testing, and debugging."),
    ModuleDescriptor("business_automation", 11, "Business Automation", "app.modules.workflow_automation", 13, "active", "Stage 13 active: Advanced Workflow Automation Engine with conditional branching, bounded loops, safe parallel waves, versioning, triggers, action-bound approvals, Privacy Session isolation, and Emergency Stop."),
    ModuleDescriptor("social_comms", 12, "Social Media and Communication Automation", "app.modules.social_comms", 11, "planned", "Drafting and API-based communication workflows."),
    ModuleDescriptor("voice_assistant", 13, "Voice Assistant", "app.modules.voice_assistant", 15, "active", "Stage 15 active: bidirectional Bengali/English voice interface, playback controls, local wake-word option, audio capability checks, Privacy Session isolation, and authorized Computer Operator commands."),
    ModuleDescriptor("memory_knowledge", 14, "Memory and Knowledge System", "app.modules.memory_knowledge", 7, "active", "Stage 7 active: SQLite long-term, project, preference, and conversation memory with hybrid keyword + offline semantic search, secret blocking, conflict confirmation, history, context compression, and Privacy Session / Fresh Start / Focus Mode isolation."),
    ModuleDescriptor("files_documents", 15, "File and Document Management", "app.modules.file_intelligence", 11, "active", "Stage 11 active: multi-format extraction (PDF/DOCX/XLSX formulas/PPTX/CSV/JSON/XML/HTML/TXT/MD/images), hybrid search, grounded QA, comparison, creation, editing, and approval-gated overwrite/delete."),
    ModuleDescriptor("projects_workspace", 16, "Projects and Workspace", "app.modules.projects_workspace", 7, "planned", "Isolated project contexts for owner and authorized team members."),
    ModuleDescriptor("task_scheduler", 17, "Task Scheduler and Background Agent", "app.modules.task_scheduler", 14, "planned", "Recurring jobs and local background execution logs."),
    ModuleDescriptor("security_system", 18, "Security and System Management", "app.modules.security_system", 15, "foundation_ready", "Stage 1 active: config, logging, safe error handling, CORS allow-list, and SQLite audit events."),
)


def list_modules() -> list[dict[str, object]]:
    """Return serializable metadata for all 18 SAYRON modules."""
    return [asdict(module) for module in MODULES]
