"""GitLab evidence client and API governance tests."""
import json
import sqlite3
import urllib.error
import urllib.parse

import pytest
from fastapi import HTTPException

from app.integrations.gitlab.client import GitLabClient, GitLabConfig, GitLabApiError
from app.integrations.gitlab.store import ensure_gitlab_evidence_schema
from app.api.integrations.gitlab_evidence import GitLabIntegrationIn, register_gitlab_evidence_routes


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()
    def read(self, size=-1):
        return self.payload if size < 0 else self.payload[:size]


class FakeApp:
    def __init__(self):
        self.routes = {}
    def get(self, path, **kwargs):
        return lambda fn: self.routes.setdefault(("GET", path), fn) or fn
    def post(self, path, **kwargs):
        return lambda fn: self.routes.setdefault(("POST", path), fn) or fn
    def put(self, path, **kwargs):
        return lambda fn: self.routes.setdefault(("PUT", path), fn) or fn


def test_gitlab_client_fetches_commit_merge_request_pipeline_jobs_and_report():
    calls = []
    def opener(request, timeout):
        calls.append(request)
        assert request.get_header("Private-token") == "secret-token"
        path = urllib.parse.urlparse(request.full_url).path
        if path.endswith("/repository/commits/abc123"):
            return FakeResponse({"id":"abc123","short_id":"abc123","title":"Fix","web_url":"https://gitlab.com/group/repo/-/commit/abc123"})
        if path.endswith("/merge_requests"):
            return FakeResponse([{"id":9,"iid":3,"title":"Fix MR","state":"merged","sha":"abc123","web_url":"https://gitlab.com/group/repo/-/merge_requests/3"}])
        if path.endswith("/pipelines"):
            return FakeResponse([{"id":77,"sha":"abc123","status":"success","web_url":"https://gitlab.com/group/repo/-/pipelines/77"}])
        if path.endswith("/pipelines/77/jobs"):
            return FakeResponse([{"id":88,"name":"test","stage":"test","status":"success","web_url":"https://gitlab.com/group/repo/-/jobs/88"}])
        if path.endswith("/pipelines/77/test_report"):
            return FakeResponse({"total":{"count":12,"success":12,"failed":0},"test_suites":[]})
        raise AssertionError(path)
    result = GitLabClient(GitLabConfig("https://gitlab.com/api/v4","group/repo","secret-token"),opener=opener).fetch_commit_evidence("abc123")
    assert result["commit_sha"] == "abc123"
    assert result["merge_requests"][0]["iid"] == 3
    assert result["pipeline"]["status"] == "success"
    assert result["jobs"][0]["status"] == "success"
    assert result["test_report"]["total"]["success"] == 12
    assert len(calls) == 5
    assert "secret-token" not in json.dumps(result)


def test_gitlab_client_encodes_project_path_and_classifies_retryable_errors():
    calls = []
    def opener(request, timeout):
        calls.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 503, "Unavailable", {}, None)
    client = GitLabClient(GitLabConfig("https://gitlab.com/api/v4","group/sub/repo","token"),opener=opener)
    assert client._project_path("group/sub/repo") == "group%2Fsub%2Frepo"
    with pytest.raises(GitLabApiError) as exc:
        client._get("projects/123")
    assert exc.value.retryable is True
    assert "token" not in str(exc.value)


def make_api():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE project_members(project_id TEXT,member_id TEXT,role TEXT);
        CREATE TABLE artifacts(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,task_id TEXT NOT NULL,
            commit_sha TEXT,metadata TEXT,created_at TEXT);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
        INSERT INTO project_members VALUES('p1','manager1','manager');
        INSERT INTO artifacts VALUES('artifact1','tenant-a','task1','abc123','{}','2026-12-10T00:00:00Z');
    """)
    ensure_gitlab_evidence_schema(lambda: db)
    current = {"id":"member1","actor_type":"MEMBER","tenant_id":"tenant-a","role":"member"}
    db.execute("INSERT INTO project_members VALUES('p1','member1','member')")
    events = []
    def actor(_):
        return dict(current)
    def access(_c,pid,_actor,write=False):
        if pid != "p1":
            raise HTTPException(404,"Project not found")
    def event(c,typ,member,task,payload,**kwargs):
        events.append((typ,payload))
    app=FakeApp()
    register_gitlab_evidence_routes(app,lambda:db,actor,access,
        lambda:"2026-12-10T01:00:00Z",event,lambda _c:None)
    return db,current,events,app


def test_gitlab_integration_config_is_manager_only_and_never_returns_token(monkeypatch):
    monkeypatch.setenv("DAEP_GITLAB_ALLOWED_HOSTS","gitlab.com")
    monkeypatch.setenv("DAEP_GITLAB_TEST_TOKEN","top-secret")
    db,current,events,app=make_api()
    put=app.routes[("PUT","/api/v1/projects/{project_id}/gitlab-integration")]
    get=app.routes[("GET","/api/v1/projects/{project_id}/gitlab-integration")]
    body=GitLabIntegrationIn(base_url="https://gitlab.com/api/v4",gitlab_project_id="group/repo",
        token_secret_ref="DAEP_GITLAB_TEST_TOKEN",enabled=True)
    with pytest.raises(HTTPException) as forbidden:
        put("p1",body,authorization="member")
    assert forbidden.value.status_code==403
    current["id"]="manager1"
    current["role"]="manager"
    saved=put("p1",body,authorization="manager")
    assert saved["token_configured"] is True
    result=get("p1",authorization="manager")
    assert result["gitlab_project_id"]=="group/repo"
    assert result["token_configured"] is True
    assert "top-secret" not in json.dumps(result)
    with pytest.raises(HTTPException) as host:
        put("p1",GitLabIntegrationIn(base_url="https://127.0.0.1:5432/api/v4",
            gitlab_project_id="group/repo",token_secret_ref="DAEP_GITLAB_TEST_TOKEN"),authorization="manager")
    assert host.value.status_code==422


def test_gitlab_sync_persists_immutable_snapshots_and_tenant_scopes(monkeypatch):
    db,current,events,app=make_api()
    current["role"]="manager"
    db.execute("""INSERT INTO project_gitlab_integrations
        (project_id,tenant_id,base_url,gitlab_project_id,token_secret_ref,enabled,
         created_by_member_id,updated_by_member_id,created_at,updated_at)
        VALUES('p1','tenant-a','https://gitlab.com/api/v4','group/repo','DAEP_GITLAB_TEST_TOKEN',
               1,'manager1','manager1','2026-12-10T00:00:00Z','2026-12-10T00:00:00Z')""")
    db.commit()
    monkeypatch.setenv("DAEP_GITLAB_TEST_TOKEN","never-return-this-token")
    import app.api.integrations.gitlab_evidence as api
    class StubClient:
        def __init__(self,config):
            assert config.token=="never-return-this-token"
        def fetch_commit_evidence(self,sha):
            return {"provider":"gitlab","commit_sha":sha,"commit":{"web_url":"https://gitlab.com/group/repo/-/commit/abc123"}}
    monkeypatch.setattr(api,"GitLabClient",StubClient)
    sync=app.routes[("POST","/api/v1/projects/{project_id}/artifacts/{artifact_id}/engineering-evidence/sync")]
    first=sync("p1","artifact1",authorization="manager")
    second=sync("p1","artifact1",authorization="manager")
    assert first["sync_status"]=="SUCCEEDED"
    assert second["snapshot_id"]!=first["snapshot_id"]
    rows=db.execute("SELECT * FROM artifact_engineering_evidence_snapshots ORDER BY fetched_at,id").fetchall()
    assert len(rows)==2
    assert all(row["sync_status"]=="SUCCEEDED" for row in rows)
    assert all("never-return-this-token" not in row["evidence_json"] for row in rows)
    assert len([item for item in events if item[0]=="artifact.engineering_evidence.synced"])==2
    history=app.routes[("GET","/api/v1/projects/{project_id}/artifacts/{artifact_id}/engineering-evidence")]
    result=history("p1","artifact1",authorization="manager")
    assert len(result["items"])==2
    current["tenant_id"]="tenant-b"
    with pytest.raises(HTTPException) as hidden:
        history("p1","artifact1",authorization="other")
    assert hidden.value.status_code==404


def test_gitlab_sync_requires_configured_server_secret_and_commit_sha(monkeypatch):
    db,current,events,app=make_api()
    sync=app.routes[("POST","/api/v1/projects/{project_id}/artifacts/{artifact_id}/engineering-evidence/sync")]
    with pytest.raises(HTTPException) as no_config:
        sync("p1","artifact1",authorization="member")
    assert no_config.value.status_code==409
    db.execute("""INSERT INTO project_gitlab_integrations
        (project_id,tenant_id,base_url,gitlab_project_id,token_secret_ref,enabled,created_at,updated_at)
        VALUES('p1','tenant-a','https://gitlab.com/api/v4','group/repo','DAEP_GITLAB_MISSING_TOKEN',
               1,'now','now')""")
    db.commit()
    with pytest.raises(HTTPException) as no_secret:
        sync("p1","artifact1",authorization="member")
    assert no_secret.value.status_code==409
    db.execute("UPDATE artifacts SET commit_sha=NULL WHERE id='artifact1'")
    db.execute("UPDATE project_gitlab_integrations SET token_secret_ref='DAEP_GITLAB_TEST_TOKEN' WHERE project_id='p1'")
    db.commit()
    monkeypatch.setenv("DAEP_GITLAB_TEST_TOKEN","x")
    with pytest.raises(HTTPException) as no_sha:
        sync("p1","artifact1",authorization="member")
    assert no_sha.value.status_code==422
