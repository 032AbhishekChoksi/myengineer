"""Deterministic Markdown, HTML, and ReportLab PDF report generator (zero network calls)."""

from __future__ import annotations

import html
import io
from dataclasses import dataclass, field

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, Preformatted, SimpleDocTemplate, Spacer

from app.security.redactor import Redactor


@dataclass(frozen=True)
class ReportData:
    """DB-backed factual data for report generation."""

    project_name: str
    overview: str
    how_to_run: str
    architecture: str
    tasks_completed: int
    tasks_failed: int
    tests_passed: int
    tests_failed: int
    total_cost_usd: float
    files_changed: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    known_issues: list[str] = field(default_factory=list)


def render_markdown_report(data: ReportData, *, redactor: Redactor | None = None) -> str:
    """Render a deterministic Markdown report with DB-backed counts."""
    red = redactor or Redactor()
    lines = [
        f"# {red.redact_text(data.project_name)} — Engineering Report",
        "",
        "## Table of Contents",
        "1. Overview",
        "2. How to Run & Test",
        "3. Architecture",
        "4. Execution & Verification Summary",
        "5. Files Changed",
        "6. Decisions & Sources",
        "7. Known Issues",
        "",
        "## 1. Overview",
        red.redact_text(data.overview or "No overview recorded."),
        "",
        "## 2. How to Run & Test",
        red.redact_text(data.how_to_run or "See project README."),
        "",
        "## 3. Architecture",
        red.redact_text(data.architecture or "No architecture notes recorded."),
        "",
        "## 4. Execution & Verification Summary",
        f"- Tasks completed: {data.tasks_completed}",
        f"- Tasks failed: {data.tasks_failed}",
        f"- Tests passed: {data.tests_passed}",
        f"- Tests failed: {data.tests_failed}",
        f"- Total LLM cost: ${data.total_cost_usd:.4f}",
        "",
        f"## 5. Files Changed ({len(data.files_changed)})",
    ]
    for f in data.files_changed:
        lines.append(f"- `{red.redact_text(f)}`")
    lines.extend(["", "## 6. Decisions & Sources"])
    for d in data.decisions:
        lines.append(f"- Decision: {red.redact_text(d)}")
    for s in data.sources:
        lines.append(f"- Source: {red.redact_text(s)}")
    lines.extend(["", "## 7. Known Issues"])
    if not data.known_issues:
        lines.append("- None recorded.")
    else:
        for ki in data.known_issues:
            lines.append(f"- {red.redact_text(ki)}")
    return "\n".join(lines)


def render_html_report(data: ReportData, *, redactor: Redactor | None = None) -> str:
    """Render an offline, sanitized HTML report (zero remote resources)."""
    md = render_markdown_report(data, redactor=redactor)
    escaped = html.escape(md)
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(data.project_name)} Report</title>"
        "<style>body{font-family:sans-serif;max-width:860px;margin:2rem auto;line-height:1.5}"
        "pre{white-space:pre-wrap;background:#f8fafc;padding:1rem;border-radius:6px}</style>"
        f"</head><body><pre>{escaped}</pre></body></html>"
    )


def render_pdf_report(data: ReportData, *, redactor: Redactor | None = None) -> bytes:
    """Render a deterministic PDF using ReportLab with bundled fonts and zero network calls."""
    md = render_markdown_report(data, redactor=redactor)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=letter,
        title=f"{data.project_name} Report",
        author="MyEngineer",
        invariant=1,  # deterministic PDF output for identical inputs
    )
    styles = getSampleStyleSheet()
    story = []
    for line in md.splitlines():
        if line.startswith("# "):
            story.append(Paragraph(html.escape(line[2:]), styles["Title"]))
            story.append(Spacer(1, 8))
        elif line.startswith("## "):
            story.append(Spacer(1, 6))
            story.append(Paragraph(html.escape(line[3:]), styles["Heading2"]))
        elif line.startswith("- "):
            story.append(Paragraph(f"&bull; {html.escape(line[2:])}", styles["BodyText"]))
        elif line.strip():
            story.append(Preformatted(line, styles["Code"]))
    doc.build(story)
    return buf.getvalue()
