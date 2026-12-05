"""15 UI/API/PostgreSQL connection scenarios, independent in any execution order."""
from playwright.sync_api import expect


def row(page, title):
    return page.get_by_test_id("task-row").filter(has=page.get_by_text(title, exact=True))


def task_in_db(db, project, title):
    return db.execute("SELECT * FROM tasks WHERE project_id=%s AND title=%s", (project["id"], title)).fetchone()


def save_dialog(page):
    page.get_by_role("dialog").get_by_role("button", name="保存する").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.get_by_role("status").filter(has_text="タスクを保存しました")).to_be_visible()


def test_project_list(page, base_url, project):
    page.goto(base_url)
    expect(page.get_by_role("heading", name="プロジェクト", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name=project["name"], exact=True)).to_be_visible()
    expect(page.get_by_role("link", name=project["name"], exact=True)).to_contain_text(project["description"])


def test_create_project(page, base_url, sandbox, db):
    page.goto(base_url)
    name = sandbox + "新規プロジェクト"
    page.get_by_label("プロジェクト名").fill(name)
    page.get_by_label("プロジェクトの説明").fill("UIから保存")
    page.get_by_role("button", name="プロジェクトを作成").click()
    expect(page.get_by_role("link", name=name, exact=True)).to_be_visible()
    saved = db.execute("SELECT * FROM projects WHERE name=%s", (name,)).fetchone()
    assert saved["description"] == "UIから保存"


def test_project_name_required(page, base_url, sandbox, db):
    page.goto(base_url)
    page.get_by_label("プロジェクト名").fill("   ")
    page.get_by_role("button", name="プロジェクトを作成").click()
    expect(page.get_by_role("alert")).to_have_text("プロジェクト名を入力してください")
    assert db.execute("SELECT count(*) AS count FROM projects WHERE name LIKE %s", (sandbox + "%",)).fetchone()["count"] == 0


def test_navigate_to_project(page, base_url, project):
    page.goto(base_url)
    page.get_by_role("link", name=project["name"], exact=True).click()
    expect(page).to_have_url(f"{base_url}/projects/{project['id']}")
    expect(page.get_by_role("heading", name=project["name"], exact=True)).to_be_visible()
    expect(page.get_by_text("該当するタスクはありません")).to_be_visible()
    page.get_by_role("link", name="← プロジェクト一覧").click()
    expect(page).to_have_url(base_url + "/")


def test_create_task(detail, db, project):
    detail.get_by_role("button", name="＋ タスクを追加").click()
    dialog = detail.get_by_role("dialog")
    dialog.get_by_label("タスク名").fill("新しいタスク")
    dialog.get_by_label("タスクの説明").fill("画面から作成した説明")
    dialog.get_by_label("期限").fill("2027-02-15")
    save_dialog(detail)
    expect(row(detail, "新しいタスク")).to_contain_text("2027-02-15")
    saved = task_in_db(db, project, "新しいタスク")
    assert saved["description"] == "画面から作成した説明"
    assert str(saved["due_date"]) == "2027-02-15"


def test_edit_task(detail, db, project):
    detail.get_by_role("button", name="A UI設計を編集", exact=True).click()
    dialog = detail.get_by_role("dialog")
    dialog.get_by_label("タスク名").fill("A UI設計を更新")
    dialog.get_by_label("タスクの説明").fill("レビューを反映")
    save_dialog(detail)
    expect(row(detail, "A UI設計を更新")).to_contain_text("レビューを反映")
    assert task_in_db(db, project, "A UI設計") is None
    assert task_in_db(db, project, "A UI設計を更新")["description"] == "レビューを反映"


def test_change_status(detail, db, project):
    detail.get_by_role("button", name="A UI設計を編集", exact=True).click()
    detail.get_by_role("dialog").get_by_label("ステータス", exact=True).select_option("done")
    save_dialog(detail)
    expect(row(detail, "A UI設計")).to_contain_text("完了")
    assert task_in_db(db, project, "A UI設計")["status"] == "done"


def test_change_priority(detail, db, project):
    detail.get_by_role("button", name="C 運用手順を編集", exact=True).click()
    detail.get_by_role("dialog").get_by_label("優先度", exact=True).select_option("high")
    save_dialog(detail)
    expect(row(detail, "C 運用手順")).to_contain_text("● 高")
    assert task_in_db(db, project, "C 運用手順")["priority"] == "high"


def test_delete_task(detail, db, project):
    detail.get_by_role("button", name="A UI設計を削除", exact=True).click()
    detail.get_by_role("dialog").get_by_role("button", name="削除する", exact=True).click()
    expect(row(detail, "A UI設計")).to_have_count(0)
    expect(detail.get_by_test_id("task-row")).to_have_count(2)
    assert task_in_db(db, project, "A UI設計") is None


def test_search_tasks(detail):
    detail.get_by_label("タスクを検索", exact=True).fill("API")
    expect(detail.get_by_test_id("task-row")).to_have_count(1)
    expect(row(detail, "B API実装")).to_be_visible()
    detail.get_by_label("タスクを検索", exact=True).fill("一致しないタイトル")
    expect(detail.get_by_test_id("task-row")).to_have_count(0)
    expect(detail.get_by_text("該当するタスクはありません")).to_be_visible()
    detail.get_by_label("タスクを検索", exact=True).fill("")
    expect(detail.get_by_test_id("task-row")).to_have_count(3)


def test_filter_status(detail):
    detail.get_by_label("ステータスで絞り込み").select_option("doing")
    expect(detail.get_by_test_id("task-row")).to_have_count(1)
    expect(row(detail, "B API実装")).to_be_visible()


def test_filter_priority(detail):
    detail.get_by_label("優先度で絞り込み").select_option("high")
    expect(detail.get_by_test_id("task-row")).to_have_count(1)
    expect(row(detail, "A UI設計")).to_be_visible()


def test_sort_tasks(detail):
    titles = detail.get_by_test_id("task-row").locator("td:first-child strong")
    expect(titles).to_have_text(["C 運用手順", "A UI設計", "B API実装"])
    detail.get_by_label("並び順").select_option("title")
    expect(titles).to_have_text(["A UI設計", "B API実装", "C 運用手順"])
    detail.get_by_label("並び順").select_option("created")
    expect(titles).to_have_text(["C 運用手順", "A UI設計", "B API実装"])
    detail.get_by_label("並び順").select_option("priority")
    expect(titles).to_have_text(["A UI設計", "B API実装", "C 運用手順"])


def test_persist_after_reload(detail, db, project):
    detail.get_by_role("button", name="A UI設計を編集", exact=True).click()
    dialog = detail.get_by_role("dialog")
    dialog.get_by_label("タスクの説明").fill("再読み込みしても保持する")
    dialog.get_by_label("ステータス", exact=True).select_option("doing")
    save_dialog(detail)
    detail.reload()
    expect(row(detail, "A UI設計")).to_contain_text("再読み込みしても保持する")
    expect(row(detail, "A UI設計")).to_contain_text("進行中")
    saved = task_in_db(db, project, "A UI設計")
    assert saved["description"] == "再読み込みしても保持する"
    assert saved["status"] == "doing"


def test_cancel_delete(detail, db, project):
    detail.get_by_role("button", name="A UI設計を削除", exact=True).click()
    detail.get_by_role("dialog").get_by_role("button", name="キャンセル", exact=True).click()
    expect(detail.get_by_role("dialog")).to_have_count(0)
    expect(row(detail, "A UI設計")).to_be_visible()
    assert task_in_db(db, project, "A UI設計") is not None
