"""Stage 13: Built-in reusable Workflow Templates."""

from __future__ import annotations

from app.modules.workflow_automation.types import WorkflowTemplate


def get_builtin_templates() -> list[WorkflowTemplate]:
    return [
        WorkflowTemplate(
            template_id="tpl-doc-summary-report",
            name="Summarize Document & Create Report",
            description="Search/read a document with Stage 11 File Intelligence, summarize it, and generate a clean report file.",
            category="documents",
            variables={"query": "project summary", "report_filename": "summary_report.md"},
            steps=[
                {"step_id": "s1", "node_type": "file_search", "title": "Search matching documents", "params": {"query": "{{query}}"}, "output_key": "search"},
                {"step_id": "s2", "node_type": "summarize", "title": "Summarize findings", "depends_on": ["s1"], "params": {"text": "{{steps.s1.summary}}"}, "output_key": "summary"},
                {"step_id": "s3", "node_type": "file_create", "title": "Create summary report", "depends_on": ["s2"], "params": {"filename": "{{report_filename}}", "doc_format": "md", "title": "Summary Report", "content": "{{steps.s2.text}}"}},
            ],
        ),
        WorkflowTemplate(
            template_id="tpl-research-and-save",
            name="Research Website & Save Findings",
            description="Open a target URL via Stage 10 Browser Automation, extract sanitized content, summarize, and save notes.",
            category="research",
            variables={"url": "https://example.com", "output_file": "research_notes.txt"},
            steps=[
                {"step_id": "s1", "node_type": "browser_navigate", "title": "Navigate to website", "params": {"url": "{{url}}"}},
                {"step_id": "s2", "node_type": "browser_extract", "title": "Extract webpage content", "depends_on": ["s1"], "params": {}},
                {"step_id": "s3", "node_type": "summarize", "title": "Summarize webpage", "depends_on": ["s2"], "params": {"text": "{{steps.s2.text}}"}},
                {"step_id": "s4", "node_type": "file_create", "title": "Save findings", "depends_on": ["s3"], "params": {"filename": "{{output_file}}", "doc_format": "txt", "title": "Research Notes", "content": "{{steps.s3.text}}"}},
            ],
        ),
        WorkflowTemplate(
            template_id="tpl-organize-downloads",
            name="Organize Downloaded Files",
            description="Inspect files in workspace and prepare an organization summary before any approved move/delete.",
            category="files",
            variables={"folder_query": "downloads"},
            suggested_trigger="file_change",
            steps=[
                {"step_id": "s1", "node_type": "file_search", "title": "Scan target files", "params": {"query": "{{folder_query}}"}},
                {"step_id": "s2", "node_type": "condition", "title": "Check if files matched", "depends_on": ["s1"], "condition": {"field": "steps.s1.match_count", "op": ">", "value": 0}, "true_branch": ["s3"], "false_branch": ["s4"]},
                {"step_id": "s3", "node_type": "draft_message", "title": "Draft organization summary", "depends_on": ["s2"], "params": {"body": "Found {{steps.s1.match_count}} matching files ready to organize."}},
                {"step_id": "s4", "node_type": "draft_message", "title": "No files found notice", "depends_on": ["s2"], "params": {"body": "No matching files found to organize."}},
            ],
        ),
        WorkflowTemplate(
            template_id="tpl-media-batch-check",
            name="Batch Media Processing Check",
            description="Verify Stage 12 FFmpeg media capabilities and loop over provided assets safely.",
            category="media",
            variables={"items": []},
            steps=[
                {"step_id": "s1", "node_type": "loop", "title": "Iterate media batch (bounded)", "params": {"items": "{{items}}"}, "max_iterations": 10},
                {"step_id": "s2", "node_type": "draft_message", "title": "Prepare batch report", "depends_on": ["s1"], "params": {"body": "Processed {{steps.s1.iteration_count}} item(s)."}},
            ],
        ),
        WorkflowTemplate(
            template_id="tpl-recurring-status-draft",
            name="Recurring Client Status Draft",
            description="Pull project context from Stage 7 Memory and draft a client status email (sending requires explicit approval).",
            category="business",
            suggested_trigger="recurring",
            variables={"project_topic": "weekly status", "recipient": "client@example.com"},
            steps=[
                {"step_id": "s1", "node_type": "memory_read", "title": "Read project memory", "params": {"query": "{{project_topic}}"}},
                {"step_id": "s2", "node_type": "draft_email", "title": "Draft status email", "depends_on": ["s1"], "params": {"subject": "Weekly Status Update", "body": "{{steps.s1.context}}"}},
                {"step_id": "s3", "node_type": "send_email", "title": "Send status email (approval required)", "depends_on": ["s2"], "params": {"to": "{{recipient}}", "subject": "Weekly Status Update", "body": "{{steps.s2.body}}"}},
            ],
        ),
    ]
