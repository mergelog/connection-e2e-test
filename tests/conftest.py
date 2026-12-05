"""Every data/client/DB fixture is function-scoped; no global DB reset."""
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import psycopg
from psycopg.rows import dict_row
import pytest


def pytest_configure(config):
    report = os.environ.get('E2E_CASE_REPORT')
    if report and not hasattr(config, 'workerinput'):
        from scripts.case_report import CaseReport
        config.pluginmanager.register(CaseReport(report))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    result = yield
    report = result.get_result()
    report.e2e_workload = next((name for name in ['slow', 'instant'] if item.get_closest_marker(name)), 'standard')


@pytest.fixture
def api():
    with httpx.Client(base_url=os.environ["API_URL"], timeout=15) as client:
        yield client


@pytest.fixture
def db():
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, row_factory=dict_row) as connection:
        yield connection


@pytest.fixture
def sandbox(db):
    prefix = f"e2e-{uuid4().hex}-"
    yield prefix
    # This generated prefix contains no LIKE wildcards. Cleanup must work even
    # when the API under test has failed; foreign keys remove dependent rows.
    db.execute("DELETE FROM projects WHERE name LIKE %s", (prefix + "%",))


@pytest.fixture
def project(api, sandbox):
    response = api.post("/api/projects", json={"name": sandbox + "サイト改善", "description": "品質と使いやすさを高める"})
    response.raise_for_status()
    return response.json()


@pytest.fixture
def seeded(db, project):
    tasks = []
    start = datetime.now(timezone.utc)
    bodies = [
        {"title": "C 運用手順", "description": "手順書をまとめる", "status": "done", "priority": "low"},
        {"title": "A UI設計", "description": "画面を整理する", "status": "todo", "priority": "high"},
        {"title": "B API実装", "description": "接続を確認する", "status": "doing", "priority": "medium"},
    ]
    with db.transaction():
        for index, body in enumerate(bodies):
            task = db.execute(
                """INSERT INTO tasks(id, project_id, title, description, status, priority, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
                (uuid4(), project["id"], body["title"], body["description"], body["status"],
                 body["priority"], start + timedelta(microseconds=index)),
            ).fetchone()
            # Preserve the HTTP fixture's string IDs for existing API/UI assertions.
            tasks.append({**task, "id": str(task["id"]), "project_id": str(task["project_id"])})
    return tasks


@pytest.fixture
def detail(page, base_url, project, seeded):
    page.goto(f"{base_url}/projects/{project['id']}")
    from playwright.sync_api import expect
    expect(page.get_by_role("heading", name=project["name"], exact=True)).to_be_visible()
    expect(page.get_by_test_id("task-row")).to_have_count(3)
    return page


@pytest.fixture
def settings(page, base_url, project):
    from playwright.sync_api import expect
    page.goto(f"{base_url}/projects/{project['id']}/settings")
    expect(page.get_by_label("プロジェクト名", exact=True)).to_have_value(project["name"])
    return page


@pytest.fixture
def task_detail(page, base_url, project, seeded):
    from playwright.sync_api import expect
    page.goto(f"{base_url}/projects/{project['id']}/tasks/{seeded[1]['id']}")
    expect(page.get_by_role("heading", name="A UI設計", exact=True)).to_be_visible()
    expect(page.get_by_text("コメントはまだありません", exact=True)).to_be_visible()
    return page


@pytest.fixture
def commented(api, project, seeded):
    response = api.post(
        f"/api/projects/{project['id']}/tasks/{seeded[1]['id']}/comments",
        json={"body": "レビューをお願いします"},
    )
    response.raise_for_status()
    return response.json()


@pytest.fixture
def long_detail(page, base_url, db, project):
    from playwright.sync_api import expect
    start = datetime.now(timezone.utc)
    with db.transaction(), db.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO tasks(id, project_id, title, description, created_at)
               VALUES (%s, %s, %s, %s, %s)""",
            [(uuid4(), project["id"], f"スクロールタスク {index:02}",
              f"一覧の位置を確認するためのタスク {index:02}", start + timedelta(microseconds=index))
             for index in range(36)],
        )
    page.goto(f"{base_url}/projects/{project['id']}")
    expect(page.get_by_test_id("task-row")).to_have_count(36)
    return page


@pytest.fixture
def long_comments(page, base_url, db, project, seeded):
    from playwright.sync_api import expect
    start = datetime.now(timezone.utc)
    with db.transaction(), db.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO comments(id, task_id, body, created_at) VALUES (%s, %s, %s, %s)",
            [(uuid4(), seeded[1]["id"], f"履歴コメント {index:02}\n確認事項を記録しています。",
              start + timedelta(microseconds=index)) for index in range(18)],
        )
    page.goto(f"{base_url}/projects/{project['id']}/tasks/{seeded[1]['id']}")
    expect(page.get_by_test_id("comment")).to_have_count(18)
    return page
