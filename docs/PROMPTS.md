# Agent Prompts Reference

All agent prompts are Jinja2 templates under `backend/app/prompts/` and declare a `PROMPT_VERSION` header recorded in `agent_started` / `agent_finished` events.

| Template | Agent | Role | Version | Inputs | Known Failure Modes |
| --- | --- | --- | --- | --- | --- |
| `agent_system.j2` | Executor | `coding` | `1.0` | `workspace_path`, `os_info`, `runtime_info` | May skip verification if not reminded; mitigated by `complete_step` evidence check. |
| `router.j2` | `RouterAgent` | `fast` | `1.0` | `is_empty`, `workspace_tree`, `prior_task_*` | Short ambiguous prompts ("fix it"); mitigated by `confidence < 0.55` clarification guardrail. |
| `planner.j2` | `PlannerAgent` | `reasoning` | `1.0` | `intent`, `min_steps`, `max_steps`, `project_brief`, `repo_map`, `validation_errors`, `revise_context` | Cyclic or missing-verify plans; mitigated by `validate_plan` + 1 automatic repair retry. |
| `summarizer.j2` | `SummarizerAgent` | `fast` | `1.0` | `goal`, `project_brief`, `step_summaries`, `changed_files`, `research_block` | Over-claiming unverified results; mitigated by grounding in `step_summaries`. |
| `research_queries.j2` | `Researcher` | `fast` | `1.0` | `prior_queries`, `question` | Overly broad queries; mitigated by instructing official-doc focus. |
| `research_distill.j2` | `Researcher` | `fast` | `1.0` | `source_id`, `chunk_idx`, `<untrusted_content>` | Prompt injection in page text; mitigated structurally (`tools=None`) + `<untrusted_content>` fencing. |
| `research_synth.j2` | `Researcher` | `reasoning` | `1.0` | `question`, `distilled_findings` | Fabricated citations; mitigated by pure-code `validate_citations` dropping unbacked claims. |
| `debugger.j2` | Debug Loop | `coding` | `6.0.0` | `failure_id`, `verify_command`, `rendered_failures`, `tried_and_failed` | Repeating failed patches or tampering with tests; mitigated by `submit_diagnosis` tool gating, diff similarity rejection, and `tamper.py`. |
| `self_review.j2` | `SelfReviewAgent` | `fast` | `6.0.0` | `goal`, `diff_text` | Nitpicking style over substance; mitigated by tool-less advisory-only output. |
