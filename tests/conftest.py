"""Every data/client/DB fixture is function-scoped; no global DB reset."""
import os
from uuid import uuid4

import httpx
import psycopg
from psycopg.rows import dict_row
import pytest


@pytest.fixture
def api():
    with httpx.Client(base_url=os.environ["API_URL"], timeout=15) as client:
        yield client


@pytest.fixture
def db():
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, row_factory=dict_row) as connection:
        yield connection


@pytest.fixture
def sandbox(api):
    prefix = f"e2e-{uuid4().hex}-"
    yield prefix
    response = api.get("/api/projects")
    response.raise_for_status()
    for project in response.json():
        if project["name"].startswith(prefix):
            response = api.delete(f"/api/projects/{project['id']}")
            response.raise_for_status()


@pytest.fixture
def project(api, sandbox):
    response = api.post("/api/projects", json={"name": sandbox + "サイト改善", "description": "品質と使いやすさを高める"})
    response.raise_for_status()
    return response.json()


@pytest.fixture
def seeded(api, project):
    tasks = []
    for body in [
        {"title": "C 運用手順", "description": "手順書をまとめる", "status": "done", "priority": "low"},
        {"title": "A UI設計", "description": "画面を整理する", "status": "todo", "priority": "high"},
        {"title": "B API実装", "description": "接続を確認する", "status": "doing", "priority": "medium"},
    ]:
        response = api.post(f"/api/projects/{project['id']}/tasks", json=body)
        response.raise_for_status()
        tasks.append(response.json())
    return tasks


@pytest.fixture
def detail(page, base_url, project, seeded):
    page.goto(f"{base_url}/projects/{project['id']}")
    from playwright.sync_api import expect
    expect(page.get_by_role("heading", name=project["name"], exact=True)).to_be_visible()
    expect(page.get_by_test_id("task-row")).to_have_count(3)
    return page
