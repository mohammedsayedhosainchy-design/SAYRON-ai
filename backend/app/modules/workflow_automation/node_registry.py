"""Stage 13: Reusable Workflow Node Registry covering all SAYRON capabilities."""

from __future__ import annotations

from app.modules.workflow_automation.types import NodeCategory, NodeDefinition, RiskLevel


def build_default_node_registry() -> dict[str, NodeDefinition]:
    nodes: list[NodeDefinition] = [
        # --- AI & Reasoning ---
        NodeDefinition("ai_prompt", NodeCategory.AI_REASONING, "AI Prompt", "Send a prompt through CoreAIBrain + Stage 6 Intelligent Model Router.", RiskLevel.LOW, False, "", True, ["prompt"], 6),
        NodeDefinition("text_generate", NodeCategory.AI_REASONING, "Text Generation", "Generate structured text or drafts via routed AI model.", RiskLevel.LOW, False, "", True, ["prompt"], 6),
        NodeDefinition("summarize", NodeCategory.AI_REASONING, "Summarize", "Summarize provided text or document output.", RiskLevel.LOW, False, "", True, [], 6),
        NodeDefinition("classify", NodeCategory.AI_REASONING, "Classify", "Classify input text into requested labels.", RiskLevel.LOW, False, "", True, ["labels"], 6),
        NodeDefinition("extract", NodeCategory.AI_REASONING, "Extract Fields", "Extract structured data points from input text.", RiskLevel.LOW, False, "", True, [], 6),
        NodeDefinition("translate", NodeCategory.AI_REASONING, "Translate", "Translate text (including Bengali and English).", RiskLevel.LOW, False, "", True, ["target_language"], 6),
        # --- Control Flow ---
        NodeDefinition("condition", NodeCategory.CONTROL_FLOW, "Condition (IF/ELSE)", "Evaluate a safe condition and route to true_branch or false_branch.", RiskLevel.LOW, False, "", False, []),
        NodeDefinition("loop", NodeCategory.CONTROL_FLOW, "Loop (Bounded)", "Repeat nested or list items with strict max_iterations cap.", RiskLevel.LOW, False, "", False, []),
        NodeDefinition("set_variable", NodeCategory.CONTROL_FLOW, "Set Variable", "Assign a mapped value into workflow variables.", RiskLevel.LOW, False, "", False, ["name"]),
        # --- File & Document (Stage 11) ---
        NodeDefinition("file_search", NodeCategory.FILE_DOCUMENT, "Search Documents", "Hybrid keyword + offline semantic search across indexed files.", RiskLevel.LOW, False, "", True, ["query"], 11),
        NodeDefinition("file_read", NodeCategory.FILE_DOCUMENT, "Read Document", "Inspect metadata and extract sanitized content from a file.", RiskLevel.LOW, False, "", True, ["file_id"], 11),
        NodeDefinition("file_extract", NodeCategory.FILE_DOCUMENT, "Extract Content", "Extract page/sheet/slide referenced text from a file.", RiskLevel.LOW, False, "", True, ["file_id"], 11),
        NodeDefinition("file_analyze", NodeCategory.FILE_DOCUMENT, "Analyze Documents", "Analyze one or more documents and answer grounded questions.", RiskLevel.LOW, False, "", True, ["file_ids"], 11),
        NodeDefinition("file_create", NodeCategory.FILE_DOCUMENT, "Create Document", "Create real PDF, DOCX, XLSX, PPTX, CSV, HTML, JSON, MD, or TXT file.", RiskLevel.MODERATE, False, "", False, ["filename", "doc_format"], 11),
        NodeDefinition("file_organize", NodeCategory.FILE_DOCUMENT, "Organize Files", "Copy, move, or group files within the managed workspace.", RiskLevel.MODERATE, False, "", False, ["operation"], 11),
        NodeDefinition("file_delete", NodeCategory.FILE_DOCUMENT, "Delete File", "Delete a managed file (requires explicit approval).", RiskLevel.CRITICAL, True, "Deleting a file is permanent and requires explicit user approval.", False, ["file_id"], 11),
        NodeDefinition("file_overwrite", NodeCategory.FILE_DOCUMENT, "Overwrite File", "Overwrite an existing file in place (requires explicit approval).", RiskLevel.CRITICAL, True, "Overwriting an existing file requires explicit user approval.", False, ["file_id"], 11),
        # --- Browser (Stage 10) ---
        NodeDefinition("browser_open", NodeCategory.BROWSER, "Open Website", "Launch browser session and open target URL.", RiskLevel.LOW, False, "", False, ["url"], 10),
        NodeDefinition("browser_navigate", NodeCategory.BROWSER, "Navigate", "Navigate active browser tab to a URL.", RiskLevel.LOW, False, "", False, ["url"], 10),
        NodeDefinition("browser_extract", NodeCategory.BROWSER, "Extract Webpage", "Extract sanitized webpage text with prompt-injection delimiters.", RiskLevel.LOW, False, "", True, [], 10),
        NodeDefinition("browser_search", NodeCategory.BROWSER, "Web Research", "Run browser research task through Stage 10.", RiskLevel.LOW, False, "", False, ["instruction"], 10),
        NodeDefinition("browser_download", NodeCategory.BROWSER, "Download File", "Download an authorized file with safety checks and approval.", RiskLevel.HIGH, True, "Downloading external files requires explicit user approval.", False, ["url"], 10),
        NodeDefinition("browser_interact", NodeCategory.BROWSER, "Browser Interaction", "Perform click/fill/submit action on webpage (approval-gated).", RiskLevel.HIGH, True, "External webpage interactions require explicit user approval.", False, ["action_type"], 10),
        # --- Media (Stage 12) ---
        NodeDefinition("media_image_analyze", NodeCategory.MEDIA, "Analyze Image", "Inspect image metadata and optional OCR.", RiskLevel.LOW, False, "", True, ["asset_id"], 12),
        NodeDefinition("media_image_process", NodeCategory.MEDIA, "Process Image", "Resize, crop, convert, compress, or enhance image via FFmpeg.", RiskLevel.MODERATE, False, "", False, ["asset_id"], 12),
        NodeDefinition("media_audio_transcribe", NodeCategory.MEDIA, "Transcribe Audio", "Transcribe audio (BN/EN) when local Whisper is installed.", RiskLevel.LOW, False, "", False, ["asset_id"], 12),
        NodeDefinition("media_tts", NodeCategory.MEDIA, "Text to Speech", "Synthesize speech via configured TTS adapter.", RiskLevel.LOW, False, "", False, ["text"], 12),
        NodeDefinition("media_video_analyze", NodeCategory.MEDIA, "Analyze Video", "Inspect video metadata and detect scene changes via FFmpeg.", RiskLevel.LOW, False, "", True, ["asset_id"], 12),
        NodeDefinition("media_video_frames", NodeCategory.MEDIA, "Extract Frames", "Extract video frames or thumbnail via FFmpeg.", RiskLevel.MODERATE, False, "", False, ["asset_id"], 12),
        NodeDefinition("media_convert", NodeCategory.MEDIA, "Convert Media", "Convert/compress audio or video via FFmpeg.", RiskLevel.MODERATE, False, "", False, ["asset_id"], 12),
        # --- Computer Operations (Stage 8) ---
        NodeDefinition("computer_launch_app", NodeCategory.COMPUTER_OPS, "Launch Application", "Launch an authorized desktop application via Stage 8.", RiskLevel.MODERATE, False, "", False, ["app_name"], 8),
        NodeDefinition("computer_action", NodeCategory.COMPUTER_OPS, "Computer Operation", "Execute permission-gated desktop action via Stage 8.", RiskLevel.HIGH, True, "Desktop automation actions require explicit permission/approval.", False, ["action_type"], 8),
        NodeDefinition("computer_capture_screen", NodeCategory.COMPUTER_OPS, "Capture Screen", "Capture active screen when permitted by Stage 8.", RiskLevel.LOW, False, "", False, [], 8),
        # --- Communication & Integrations ---
        NodeDefinition("draft_email", NodeCategory.COMMUNICATION, "Draft Email", "Prepare an email draft locally (does not send).", RiskLevel.LOW, False, "", True, ["subject"]),
        NodeDefinition("draft_message", NodeCategory.COMMUNICATION, "Draft Message", "Prepare a message draft locally (does not send).", RiskLevel.LOW, False, "", True, ["body"]),
        NodeDefinition("send_email", NodeCategory.COMMUNICATION, "Send Email", "Send an email via configured connector (approval required).", RiskLevel.HIGH, True, "Sending an email affects external recipients and requires explicit approval.", False, ["to", "subject"], available_note="Requires configured email connector on Windows."),
        NodeDefinition("send_message", NodeCategory.COMMUNICATION, "Send Message", "Send an external message via configured connector (approval required).", RiskLevel.HIGH, True, "Sending a message affects external recipients and requires explicit approval.", False, ["recipient", "body"], available_note="Requires configured messaging connector on Windows."),
        NodeDefinition("publish_content", NodeCategory.COMMUNICATION, "Publish Content", "Publish content externally (approval required).", RiskLevel.HIGH, True, "Publishing content externally requires explicit approval.", False, [], available_note="Requires configured publishing connector."),
        NodeDefinition("submit_form", NodeCategory.COMMUNICATION, "Submit Form", "Submit an external form (approval required).", RiskLevel.HIGH, True, "Submitting external forms requires explicit approval.", False, []),
        NodeDefinition("make_payment", NodeCategory.COMMUNICATION, "Make Payment", "Financial action (critical approval required; never automated silently).", RiskLevel.CRITICAL, True, "Payments require explicit user approval and verified payment connector.", False, [], available_note="No payment connector configured."),
        NodeDefinition("account_settings", NodeCategory.COMMUNICATION, "Change Account Settings", "Modify account settings (critical approval required).", RiskLevel.CRITICAL, True, "Changing account settings requires explicit user approval.", False, []),
        NodeDefinition("invoke_integration", NodeCategory.COMMUNICATION, "Invoke Integration", "Call an available configured SAYRON integration.", RiskLevel.MODERATE, False, "", False, ["integration"]),
        NodeDefinition("webhook_action", NodeCategory.COMMUNICATION, "Webhook Action", "Send an approved outbound webhook request when configured.", RiskLevel.HIGH, True, "External webhook requests require explicit user approval.", False, ["url"]),
        # --- Memory, Voice & Agent ---
        NodeDefinition("memory_read", NodeCategory.MEMORY_VOICE, "Read Memory", "Query scoped Stage 7 memory respecting project/focus/privacy boundaries.", RiskLevel.LOW, False, "", True, ["query"], 7),
        NodeDefinition("memory_write", NodeCategory.MEMORY_VOICE, "Write Memory", "Save scoped non-secret knowledge to Stage 7 memory.", RiskLevel.MODERATE, False, "", False, ["content"], 7),
        NodeDefinition("voice_notify", NodeCategory.MEMORY_VOICE, "Voice Notification", "Send status notification to Stage 15 Voice Assistant.", RiskLevel.LOW, False, "", False, ["message"], 15),
        NodeDefinition("agent_delegate", NodeCategory.MEMORY_VOICE, "Delegate to Agent", "Create a scoped plan via Stage 9 Autonomous Agent.", RiskLevel.MODERATE, False, "", False, ["goal"], 9),
    ]
    return {n.node_type: n for n in nodes}


class NodeRegistry:
    """Thread-safe lookup registry of available workflow nodes."""

    def __init__(self) -> None:
        self._nodes = build_default_node_registry()

    def get(self, node_type: str) -> NodeDefinition | None:
        return self._nodes.get((node_type or "").strip().lower())

    def list_nodes(self) -> list[dict[str, object]]:
        return [n.to_dict() for n in self._nodes.values()]

    def has(self, node_type: str) -> bool:
        return self.get(node_type) is not None
