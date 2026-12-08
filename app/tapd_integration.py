"""TAPD Open API adapter for DAEP SDLC feedback items.

Uses TAPD's documented HTTP Basic Auth API. Every created bug carries a stable
DAEP marker; the adapter searches that marker before creating to recover safely
from retries after an ambiguous network outcome.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


class TapdApiError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class TapdConfig:
    api_user: str
    api_password: str
    workspace_id: str
    base_url: str = "https://api.tapd.cn"

    @classmethod
    def from_env(cls):
        user = os.getenv("DAEP_TAPD_API_USER", "").strip()
        password = os.getenv("DAEP_TAPD_API_PASSWORD", "")
        workspace_id = os.getenv("DAEP_TAPD_WORKSPACE_ID", "").strip()
        if not (user and password and workspace_id):
            return None
        if not workspace_id.isdigit():
            raise TapdApiError("DAEP_TAPD_WORKSPACE_ID must be numeric")
        return cls(user, password, workspace_id)


class TapdClient:
    def __init__(self, config: TapdConfig, *, opener=None, timeout: int = 15):
        self.config = config
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout

    def _request(self, method: str, path: str, params: dict, *, form: bool = False):
        url = self.config.base_url.rstrip("/") + "/" + path.lstrip("/")
        headers = {
            "Authorization": "Basic " + base64.b64encode(
                f"{self.config.api_user}:{self.config.api_password}".encode()
            ).decode(),
            "Accept": "application/json",
        }
        data = None
        if method == "GET":
            url += "?" + urllib.parse.urlencode(params)
        else:
            data = urllib.parse.urlencode(params).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            response = self.opener(request, timeout=self.timeout)
            raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            retryable = exc.code in (408, 425, 429) or exc.code >= 500
            raise TapdApiError(f"TAPD HTTP {exc.code}", retryable=retryable) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TapdApiError("TAPD network request failed", retryable=True) from exc
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise TapdApiError("TAPD returned invalid JSON", retryable=True) from exc
        if str(payload.get("status")) != "1":
            info = str(payload.get("info") or "TAPD request rejected")[:500]
            raise TapdApiError(info, retryable=False)
        return payload.get("data")

    @staticmethod
    def _bug_rows(data):
        if isinstance(data, list):
            return [item.get("Bug", item) if isinstance(item, dict) else {} for item in data]
        if isinstance(data, dict):
            if "Bug" in data and isinstance(data["Bug"], dict):
                return [data["Bug"]]
            if "id" in data:
                return [data]
            for value in data.values():
                if isinstance(value, list):
                    return TapdClient._bug_rows(value)
        return []

    def find_by_marker(self, marker: str):
        data = self._request("GET", "/bugs", {
            "workspace_id": self.config.workspace_id,
            "description": marker,
            "fields": "id,title,description",
        })
        for bug in self._bug_rows(data):
            if marker in str(bug.get("description") or ""):
                return str(bug.get("id") or "")
        return None

    def create_feedback_bug(self, item: dict):
        marker = f"[DAEP-FEEDBACK:{item['id']}]"
        existing = self.find_by_marker(marker)
        if existing:
            return existing
        description = "\n\n".join(filter(None, [
            str(item.get("root_cause_note") or ""),
            "纠正措施：" + str(item.get("corrective_action") or ""),
            f"反馈阶段：{item.get('feedback_stage_key') or ''}",
            f"Requirement：{item.get('requirement_id') or ''}",
            f"Task：{item.get('task_id') or ''}",
            f"Workflow Run：{item.get('workflow_run_id') or ''}",
            f"Agent Execution：{item.get('execution_id') or ''}",
            marker,
        ]))
        title = f"[DAEP回溯] {item.get('requirement_title') or item.get('requirement_id')} - {item.get('feedback_stage_key')}"
        data = self._request("POST", "/bugs", {
            "workspace_id": self.config.workspace_id,
            "title": title[:200],
            "description": description[:8000],
            "priority_label": "普通",
        })
        rows = self._bug_rows(data)
        if rows and rows[0].get("id"):
            return str(rows[0]["id"])
        if isinstance(data, dict) and data.get("id"):
            return str(data["id"])
        # Some TAPD API responses omit the created object; query the stable marker.
        found = self.find_by_marker(marker)
        if found:
            return found
        raise TapdApiError("TAPD accepted the request but did not return a verifiable bug ID", retryable=True)
