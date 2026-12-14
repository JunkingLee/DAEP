from tests.api_support import ADMIN, client, setup_project_task


def test_workbench_scopes_and_attention():
    pid, member_id, token, task = setup_project_task()
    headers = {"Authorization": f"Bearer {token}"}
    other, outsider, _, other_task = setup_project_task()
    rid = client.post("/api/v1/requirements", headers=ADMIN, json={"project_id": pid, "title": "Plan"}).json()["id"]
    extra = client.post("/api/v1/tasks", headers=ADMIN, json={"requirement_id": rid, "title": "Plan next"}).json()["id"]
    feed = client.get(f"/api/v1/me/workbench?project_id={pid}", headers=headers)
    assert feed.status_code == 200, feed.text
    assert [(t["id"], t["reason"]) for t in feed.json()["items"]] == [(task, "mine")]
    assert feed.json()["results"] == []
    attention = f"/api/v1/projects/{pid}/attention-items"
    assert client.get(attention, headers=headers).json()["items"] == []
    assert [(t["id"], t["reason"]) for t in client.get(attention, headers=ADMIN).json()["items"]] == [(extra, "unassigned")]
    detail = client.get(f"/api/v1/tasks/{task}/workspace", headers=headers).json()
    assert detail["project_id"] == pid and detail["task"]["mine"]
    for path in (f"me/workbench?project_id={other}", f"projects/{other}/attention-items", f"tasks/{other_task}/workspace"):
        response = client.get("/api/v1/" + path, headers=headers)
        assert response.status_code in (403, 404), response.text

    endpoint = f"/api/v1/tasks/{extra}/initial-assignee"
    body = {"member_id": member_id}
    assert client.post(endpoint, headers=headers, json=body).status_code == 403
    assert client.post(endpoint, headers=ADMIN, json={"member_id": outsider}).status_code == 400
    result = client.post(endpoint, headers=ADMIN, json=body)
    assert result.status_code == 200, result.text
    assert client.post(endpoint, headers=ADMIN, json=body).status_code == 409
    assert client.get(attention, headers=ADMIN).json()["items"] == []
    items = client.get(f"/api/v1/me/workbench?project_id={pid}", headers=headers).json()["items"]
    assert {t["id"] for t in items} == {task, extra}

    url = f"/api/v1/me/workbench?project_id={pid}"
    first = client.get(url + "&limit=1", headers=headers).json()
    last = client.get(url + "&limit=1&offset=1", headers=headers).json()
    assert first["total"] == 2 and first["has_more"] and not last["has_more"]
    assert first["items"][0]["id"] != last["items"][0]["id"]
    assert client.get(url + "&offset=2", headers=headers).json()["items"] == []
    assert client.get(url + "&limit=101", headers=headers).status_code == 422
    assert client.get(url + "&scope=mine&q=next", headers=headers).json()["total"] == 1
    assert client.get(url + "&scope=review", headers=headers).json()["total"] == 0
    tenant = client.post("/api/v1/tenants", headers=ADMIN, json={"name": "Isolated agenda"}).json()["id"]
    outside = client.post("/api/v1/members", headers=ADMIN, json={"tenant_id": tenant, "name": "Other"}).json()
    foreign = {"Authorization": "Bearer " + outside["token"]}
    for path in (url, attention, f"/api/v1/tasks/{task}/workspace", endpoint):
        method = client.post if path == endpoint else client.get
        kwargs = {"json": body} if method == client.post else {}
        assert method(path, headers=foreign, **kwargs).status_code in (403, 404)
