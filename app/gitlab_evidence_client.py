"""Read-only GitLab API client for collecting engineering evidence."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlparse


class GitLabApiError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True)
class GitLabConfig:
    base_url: str
    project_id: str
    token: str
    timeout: int = 15


class GitLabClient:
    """Minimal read-only GitLab REST client; credentials never enter returned data."""

    def __init__(self, config: GitLabConfig, *, opener=None):
        self.config = config
        self.opener = opener or urllib.request.urlopen

    def _url(self, path: str, params: dict | None = None) -> str:
        base = self.config.base_url.rstrip("/")
        url = base + "/" + path.lstrip("/")
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return url

    def _get(self, path: str, params: dict | None = None, *, optional: bool = False):
        request = urllib.request.Request(
            self._url(path, params),
            headers={"PRIVATE-TOKEN": self.config.token, "Accept": "application/json"},
            method="GET",
        )
        try:
            response = self.opener(request, timeout=self.config.timeout)
            raw_bytes = response.read(2_000_001)
            if len(raw_bytes) > 2_000_000:
                raise GitLabApiError("GitLab response exceeded the 2 MB safety limit")
            raw = raw_bytes.decode("utf-8")
        except urllib.error.HTTPError as exc:
            if optional and exc.code == 404:
                return None
            retryable = exc.code in (408, 425, 429) or exc.code >= 500
            raise GitLabApiError(
                f"GitLab API returned HTTP {exc.code}",
                status_code=exc.code,
                retryable=retryable,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GitLabApiError("GitLab network request failed", retryable=True) from exc
        except UnicodeError as exc:
            raise GitLabApiError("GitLab returned a non-UTF-8 response", retryable=True) from exc
        try:
            return json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise GitLabApiError("GitLab returned invalid JSON", retryable=True) from exc

    @staticmethod
    def _project_path(project_id: str) -> str:
        if not str(project_id).strip():
            raise GitLabApiError("GitLab project mapping is empty")
        return urllib.parse.quote(str(project_id).strip(), safe="")

    def fetch_commit_evidence(self, commit_sha: str) -> dict:
        sha = str(commit_sha or "").strip()
        if not sha or len(sha) > 128:
            raise GitLabApiError("A valid commit SHA is required")
        project = self._project_path(self.config.project_id)
        root = f"projects/{project}"
        commit = self._get(f"{root}/repository/commits/{urllib.parse.quote(sha, safe='')}")
        merge_requests = self._get(f"{root}/repository/commits/{urllib.parse.quote(sha, safe='')}/merge_requests") or []
        pipelines = self._get(f"{root}/pipelines", {"sha": sha, "per_page": 10, "order_by": "id", "sort": "desc"}) or []
        matching_mrs = [
            item for item in merge_requests
            if isinstance(item, dict) and (not item.get("sha") or item.get("sha") == sha)
        ]
        matching_pipelines = [
            item for item in pipelines
            if isinstance(item, dict) and (not item.get("sha") or item.get("sha") == sha)
        ]
        pipeline = matching_pipelines[0] if matching_pipelines else None
        jobs = []
        test_report = None
        if pipeline and pipeline.get("id") is not None:
            pipeline_id = urllib.parse.quote(str(pipeline["id"]), safe="")
            jobs = self._get(f"{root}/pipelines/{pipeline_id}/jobs", {"per_page": 100}) or []
            test_report = self._get(f"{root}/pipelines/{pipeline_id}/test_report", optional=True)
        parsed = urlparse(self.config.base_url)
        web_base = f"{parsed.scheme}://{parsed.netloc}"
        project_web_path = urllib.parse.quote(str(self.config.project_id).strip(), safe="/")
        return {
            "provider": "gitlab",
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "project_id": str(self.config.project_id),
            "commit_sha": sha,
            "commit": {
                "id": commit.get("id") or sha,
                "short_id": commit.get("short_id"),
                "title": commit.get("title"),
                "message": commit.get("message"),
                "author_name": commit.get("author_name"),
                "authored_date": commit.get("authored_date"),
                "committed_date": commit.get("committed_date"),
                "web_url": commit.get("web_url") or f"{web_base}/{project_web_path}/-/commit/{sha}",
            },
            "merge_requests": [
                {
                    "id": item.get("id"),
                    "iid": item.get("iid"),
                    "title": item.get("title"),
                    "state": item.get("state"),
                    "source_branch": item.get("source_branch"),
                    "target_branch": item.get("target_branch"),
                    "web_url": item.get("web_url"),
                    "merged_at": item.get("merged_at"),
                }
                for item in matching_mrs
            ],
            "pipeline": ({
                "id": pipeline.get("id"),
                "status": pipeline.get("status"),
                "ref": pipeline.get("ref"),
                "sha": pipeline.get("sha") or sha,
                "web_url": pipeline.get("web_url"),
                "created_at": pipeline.get("created_at"),
                "updated_at": pipeline.get("updated_at"),
                "duration": pipeline.get("duration"),
            } if pipeline else None),
            "jobs": [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "stage": item.get("stage"),
                    "status": item.get("status"),
                    "allow_failure": item.get("allow_failure"),
                    "web_url": item.get("web_url"),
                    "started_at": item.get("started_at"),
                    "finished_at": item.get("finished_at"),
                }
                for item in jobs if isinstance(item, dict)
            ],
            "test_report": test_report,
            "source_urls": {
                "commit": f"{web_base}/{project_web_path}/-/commit/{sha}",
                "merge_requests": f"{web_base}/{project_web_path}/-/merge_requests",
                "pipelines": f"{web_base}/{project_web_path}/-/pipelines",
            },
        }
