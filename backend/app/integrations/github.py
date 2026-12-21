"""GitHub REST API client (App token or fine-grained PAT) routed through SafeFetcher."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from app.errors import BadRequestError
from app.research.extract.scanner import scan_untrusted_content
from app.research.fetch.fetcher import SafeFetcher


class IssueBrief(BaseModel):
    """Schema-validated, distilled summary of an untrusted GitHub issue."""

    problem: str
    expected_behavior: str = ""
    repro_steps: list[str] = Field(default_factory=list)
    referenced_files: list[str] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    injection_flagged: bool = False


class GitHubClient:
    """Host-side GitHub API v3 client using SafeFetcher."""

    def __init__(
        self,
        *,
        token: str,
        api_base: str = "https://api.github.com",
        fetcher: SafeFetcher | None = None,
    ) -> None:
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._fetcher = fetcher or SafeFetcher(respect_robots=False, min_domain_interval_s=0.0)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def _api(
        self,
        method: str,
        path: str,
        *,
        json_body: object | None = None,
    ) -> Any:
        url = f"{self._api_base}/{path.lstrip('/')}"
        doc = await self._fetcher.request(method, url, headers=self._headers(), json_body=json_body)
        if doc.status >= 400:
            snippet = doc.data.decode("utf-8", errors="replace")[:300]
            raise BadRequestError(
                f"GitHub API error {doc.status}: {snippet}",
                code="github_api_error",
            )
        return json.loads(doc.data.decode("utf-8")) if doc.data else {}

    async def check_connection(self) -> dict[str, Any]:
        """Verify token validity via GET /user or /rate_limit."""
        return dict(await self._api("GET", "/rate_limit"))

    async def list_repos(self, *, per_page: int = 30) -> list[dict[str, Any]]:
        res = await self._api("GET", f"/user/repos?per_page={per_page}&sort=updated")
        return list(res) if isinstance(res, list) else []

    async def get_repo(self, owner: str, repo: str) -> dict[str, Any]:
        return dict(await self._api("GET", f"/repos/{owner}/{repo}"))

    async def get_issue(self, owner: str, repo: str, number: int) -> dict[str, Any]:
        return dict(await self._api("GET", f"/repos/{owner}/{repo}/issues/{number}"))

    async def list_issue_comments(self, owner: str, repo: str, number: int) -> list[dict[str, Any]]:
        res = await self._api("GET", f"/repos/{owner}/{repo}/issues/{number}/comments")
        return list(res) if isinstance(res, list) else []

    async def create_pull_request(
        self,
        owner: str,
        repo: str,
        *,
        title: str,
        body: str,
        head: str,
        base: str,
        draft: bool = True,
    ) -> dict[str, Any]:
        return dict(
            await self._api(
                "POST",
                f"/repos/{owner}/{repo}/pulls",
                json_body={
                    "title": title,
                    "body": body,
                    "head": head,
                    "base": base,
                    "draft": draft,
                },
            )
        )

    async def create_issue_comment(
        self, owner: str, repo: str, number: int, body: str
    ) -> dict[str, Any]:
        return dict(
            await self._api(
                "POST",
                f"/repos/{owner}/{repo}/issues/{number}/comments",
                json_body={"body": body},
            )
        )

    async def get_check_runs(self, owner: str, repo: str, ref: str) -> list[dict[str, Any]]:
        res = await self._api("GET", f"/repos/{owner}/{repo}/commits/{ref}/check-runs")
        return list(res.get("check_runs", []))

    async def check_collaborator_write(self, owner: str, repo: str, username: str) -> bool:
        try:
            res = await self._api(
                "GET", f"/repos/{owner}/{repo}/collaborators/{username}/permission"
            )
            return str(res.get("permission", "")) in {"admin", "maintain", "write"}
        except BadRequestError:
            return False


def distill_issue_to_brief(
    issue: dict[str, Any],
    comments: list[dict[str, Any]] | None = None,
) -> IssueBrief:
    """Safely distill untrusted issue title/body/comments into a bounded IssueBrief."""
    title = str(issue.get("title", "")).strip()
    body = str(issue.get("body") or "").strip()
    labels = [
        str(lbl.get("name", "")) for lbl in (issue.get("labels") or []) if isinstance(lbl, dict)
    ]
    combined = f"{title}\n{body}\n" + "\n".join(str(c.get("body", "")) for c in (comments or []))
    flags = scan_untrusted_content(combined)

    # Extract referenced file paths heuristically (no LLM tool access)
    import re

    files = sorted(
        set(re.findall(r"\b[\w./-]+\.(?:py|ts|tsx|js|go|rs|java|yaml|yml|json)\b", combined))
    )[:20]
    problem = f"{title}: {body[:400]}".strip(": ")
    return IssueBrief(
        problem=problem,
        referenced_files=files,
        labels=labels,
        injection_flagged=len(flags) > 0,
    )
