"""50 UI/API/PostgreSQL connection scenarios, independent in any execution order."""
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


def test_task_name_required(detail, db, project):
    detail.get_by_role("button", name="＋ タスクを追加").click()
    dialog = detail.get_by_role("dialog")
    dialog.get_by_label("タスク名").fill("   ")
    dialog.get_by_role("button", name="保存する").click()
    expect(dialog.get_by_role("alert")).to_have_text("タスク名を入力してください")
    assert db.execute("SELECT count(*) AS n FROM tasks WHERE project_id=%s", (project["id"],)).fetchone()["n"] == 3


def test_cancel_create_task(detail, db, project):
    detail.get_by_role("button", name="＋ タスクを追加").click()
    dialog = detail.get_by_role("dialog")
    dialog.get_by_label("タスク名").fill("保存しないタスク")
    dialog.get_by_role("button", name="キャンセル").click()
    expect(detail.get_by_role("dialog")).to_have_count(0)
    assert task_in_db(db, project, "保存しないタスク") is None
    expect(detail.get_by_test_id("task-row")).to_have_count(3)


def test_cancel_edit_task(detail, db, project):
    detail.get_by_role("button", name="A UI設計を編集", exact=True).click()
    dialog = detail.get_by_role("dialog")
    dialog.get_by_label("タスク名").fill("キャンセルした変更")
    dialog.get_by_role("button", name="キャンセル").click()
    expect(row(detail, "A UI設計")).to_be_visible()
    assert task_in_db(db, project, "A UI設計")["description"] == "画面を整理する"
    assert task_in_db(db, project, "キャンセルした変更") is None


def test_close_editor_button(detail, db, project):
    detail.get_by_role("button", name="A UI設計を編集", exact=True).click()
    dialog = detail.get_by_role("dialog")
    dialog.get_by_label("タスクの説明").fill("閉じて破棄する説明")
    dialog.get_by_role("button", name="閉じる", exact=True).click()
    expect(detail.get_by_role("dialog")).to_have_count(0)
    assert task_in_db(db, project, "A UI設計")["description"] == "画面を整理する"


def test_escape_dialog_restores_focus(detail, db, project):
    opener = detail.get_by_role("button", name="A UI設計を編集", exact=True)
    opener.click()
    detail.get_by_role("dialog").get_by_label("タスク名").fill("破棄する変更")
    detail.keyboard.press("Escape")
    expect(detail.get_by_role("dialog")).to_have_count(0)
    expect(opener).to_be_focused()
    assert task_in_db(db, project, "A UI設計") is not None
    assert task_in_db(db, project, "破棄する変更") is None


def test_dialog_traps_keyboard_focus(detail):
    detail.get_by_role("button", name="＋ タスクを追加").click()
    dialog = detail.get_by_role("dialog")
    close = dialog.get_by_role("button", name="閉じる", exact=True)
    save = dialog.get_by_role("button", name="保存する")
    save.focus()
    detail.keyboard.press("Tab")
    expect(close).to_be_focused()
    detail.keyboard.press("Shift+Tab")
    expect(save).to_be_focused()


def test_editor_resets_draft(detail):
    detail.get_by_role("button", name="A UI設計を編集", exact=True).click()
    dialog = detail.get_by_role("dialog")
    dialog.get_by_label("タスク名").fill("破棄する下書き")
    detail.keyboard.press("Escape")
    detail.get_by_role("button", name="＋ タスクを追加").click()
    dialog = detail.get_by_role("dialog")
    expect(dialog.get_by_label("タスク名")).to_have_value("")
    expect(dialog.get_by_label("タスクの説明")).to_have_value("")
    expect(dialog.get_by_label("ステータス", exact=True)).to_have_value("todo")
    expect(dialog.get_by_label("優先度", exact=True)).to_have_value("medium")


def test_clear_due_date(detail, db, project):
    detail.get_by_role("button", name="A UI設計を編集", exact=True).click()
    detail.get_by_role("dialog").get_by_label("期限").fill("2027-03-01")
    save_dialog(detail)
    expect(row(detail, "A UI設計")).to_contain_text("2027-03-01")
    detail.get_by_role("button", name="A UI設計を編集", exact=True).click()
    detail.get_by_role("dialog").get_by_label("期限").fill("")
    save_dialog(detail)
    expect(row(detail, "A UI設計")).to_contain_text("未設定")
    assert task_in_db(db, project, "A UI設計")["due_date"] is None


def test_combine_task_filters(detail):
    detail.get_by_label("タスクを検索", exact=True).fill("UI")
    detail.get_by_label("ステータスで絞り込み").select_option("todo")
    detail.get_by_label("優先度で絞り込み").select_option("high")
    expect(detail.get_by_test_id("task-row")).to_have_count(1)
    expect(row(detail, "A UI設計")).to_be_visible()
    detail.get_by_label("優先度で絞り込み").select_option("low")
    expect(detail.get_by_text("該当するタスクはありません")).to_be_visible()


def test_reset_task_filters(detail):
    detail.get_by_label("タスクを検索", exact=True).fill("API")
    detail.get_by_label("ステータスで絞り込み").select_option("doing")
    detail.get_by_label("優先度で絞り込み").select_option("medium")
    detail.get_by_label("並び順").select_option("priority")
    expect(detail.get_by_test_id("task-row")).to_have_count(1)
    detail.get_by_role("button", name="絞り込みをリセット").click()
    expect(detail.get_by_test_id("task-row")).to_have_count(3)
    expect(detail.get_by_label("タスクを検索", exact=True)).to_have_value("")
    expect(detail.get_by_label("ステータスで絞り込み")).to_have_value("")
    expect(detail.get_by_label("優先度で絞り込み")).to_have_value("")
    expect(detail.get_by_label("並び順")).to_have_value("created")


def test_search_case_insensitive(detail):
    detail.get_by_label("タスクを検索", exact=True).fill("api")
    expect(detail.get_by_test_id("task-row")).to_have_count(1)
    expect(row(detail, "B API実装")).to_be_visible()


def test_navigate_task_detail(detail, base_url, project, seeded):
    detail.get_by_role("link", name="A UI設計", exact=True).click()
    expect(detail).to_have_url(f"{base_url}/projects/{project['id']}/tasks/{seeded[1]['id']}")
    expect(detail.get_by_role("heading", name="A UI設計", exact=True)).to_be_visible()
    info = detail.get_by_role("region", name="タスク情報", exact=True)
    expect(info).to_contain_text("画面を整理する")
    expect(info).to_contain_text("未着手")
    expect(info).to_contain_text("高")


def test_task_detail_reload(task_detail):
    task_detail.reload()
    expect(task_detail.get_by_role("heading", name="A UI設計", exact=True)).to_be_visible()
    expect(task_detail.get_by_role("region", name="タスク情報", exact=True)).to_contain_text("画面を整理する")
    expect(task_detail.get_by_role("heading", name="コメント（0）", exact=True)).to_be_visible()


def test_task_detail_back(task_detail, base_url, project):
    task_detail.get_by_role("link", name="← タスク一覧", exact=True).click()
    expect(task_detail).to_have_url(f"{base_url}/projects/{project['id']}")
    expect(task_detail.get_by_test_id("task-row")).to_have_count(3)


def test_missing_task(page, base_url, project):
    from uuid import uuid4
    page.goto(f"{base_url}/projects/{project['id']}/tasks/{uuid4()}")
    expect(page.get_by_role("alert")).to_have_text("タスクを取得できませんでした。タスク一覧へ戻ってください。")
    page.get_by_role("link", name="← タスク一覧", exact=True).click()
    expect(page.get_by_role("heading", name=project["name"], exact=True)).to_be_visible()


def test_missing_project(page, base_url):
    from uuid import uuid4
    page.goto(f"{base_url}/projects/{uuid4()}")
    expect(page.get_by_role("alert")).to_have_text("プロジェクトを取得できませんでした。一覧へ戻ってください。")
    page.get_by_role("link", name="← プロジェクト一覧").click()
    expect(page).to_have_url(base_url + "/")
    expect(page.get_by_role("heading", name="プロジェクト", exact=True)).to_be_visible()


def test_navigate_project_settings(detail, base_url, project):
    detail.get_by_role("link", name="プロジェクト設定", exact=True).click()
    expect(detail).to_have_url(f"{base_url}/projects/{project['id']}/settings")
    expect(detail.get_by_role("heading", name="プロジェクト設定", exact=True)).to_be_visible()
    expect(detail.get_by_label("プロジェクト名", exact=True)).to_have_value(project["name"])
    expect(detail.get_by_label("プロジェクトの説明")).to_have_value(project["description"])


def test_rename_project(settings, project, sandbox, db):
    name = sandbox + "更新したプロジェクト"
    settings.get_by_label("プロジェクト名", exact=True).fill(name)
    settings.get_by_role("button", name="設定を保存").click()
    expect(settings.get_by_role("status")).to_have_text("プロジェクト設定を保存しました")
    assert db.execute("SELECT name FROM projects WHERE id=%s", (project["id"],)).fetchone()["name"] == name
    settings.get_by_role("link", name="← タスク一覧", exact=True).click()
    expect(settings.get_by_role("heading", name=name, exact=True)).to_be_visible()
    settings.get_by_role("link", name="← プロジェクト一覧").click()
    expect(settings.get_by_role("link", name=name, exact=True)).to_be_visible()


def test_update_project_description(settings, project, db):
    settings.get_by_label("プロジェクトの説明").fill("更新した概要\n次のリリースで対応")
    settings.get_by_role("button", name="設定を保存").click()
    expect(settings.get_by_role("status")).to_have_text("プロジェクト設定を保存しました")
    settings.reload()
    expect(settings.get_by_label("プロジェクトの説明")).to_have_value("更新した概要\n次のリリースで対応")
    assert db.execute("SELECT description FROM projects WHERE id=%s", (project["id"],)).fetchone()["description"] == "更新した概要\n次のリリースで対応"


def test_settings_name_required(settings, project, db):
    settings.get_by_label("プロジェクト名", exact=True).fill("   ")
    settings.get_by_role("button", name="設定を保存").click()
    expect(settings.get_by_role("alert")).to_have_text("プロジェクト名を入力してください")
    assert db.execute("SELECT name FROM projects WHERE id=%s", (project["id"],)).fetchone()["name"] == project["name"]


def test_cancel_project_delete(settings, project, db):
    opener = settings.get_by_role("button", name="プロジェクトを削除", exact=True)
    opener.click()
    dialog = settings.get_by_role("dialog", name="プロジェクトを削除しますか？")
    expect(dialog).to_contain_text(project["name"])
    dialog.get_by_role("button", name="キャンセル").click()
    expect(settings.get_by_role("dialog")).to_have_count(0)
    expect(opener).to_be_focused()
    assert db.execute("SELECT id FROM projects WHERE id=%s", (project["id"],)).fetchone() is not None


def test_delete_project_cascades(settings, base_url, project, seeded, commented, db):
    settings.get_by_role("button", name="プロジェクトを削除", exact=True).click()
    settings.get_by_role("dialog").get_by_role("button", name="削除する", exact=True).click()
    expect(settings).to_have_url(base_url + "/")
    expect(settings.get_by_role("heading", name="プロジェクト", exact=True)).to_be_visible()
    expect(settings.get_by_role("link", name=project["name"], exact=True)).to_have_count(0)
    assert db.execute("SELECT id FROM projects WHERE id=%s", (project["id"],)).fetchone() is None
    assert db.execute("SELECT id FROM tasks WHERE project_id=%s", (project["id"],)).fetchone() is None
    assert db.execute("SELECT id FROM comments WHERE id=%s", (commented["id"],)).fetchone() is None


def test_settings_back_discards_changes(settings, project, base_url, db):
    settings.get_by_label("プロジェクトの説明").fill("保存しない説明")
    settings.get_by_role("link", name="← タスク一覧", exact=True).click()
    expect(settings).to_have_url(f"{base_url}/projects/{project['id']}")
    expect(settings.get_by_text(project["description"], exact=True)).to_be_visible()
    assert db.execute("SELECT description FROM projects WHERE id=%s", (project["id"],)).fetchone()["description"] == project["description"]


def test_add_comment_persists(task_detail, db, seeded):
    task_detail.get_by_label("コメントを書く").fill("レビュー完了\n次の工程へ進めます")
    task_detail.get_by_role("button", name="コメントを追加").click()
    expect(task_detail.get_by_role("status")).to_have_text("コメントを追加しました")
    expect(task_detail.get_by_label("コメントを書く")).to_have_value("")
    expect(task_detail.get_by_test_id("comment")).to_have_count(1)
    saved = db.execute("SELECT body FROM comments WHERE task_id=%s", (seeded[1]["id"],)).fetchone()
    assert saved["body"] == "レビュー完了\n次の工程へ進めます"
    task_detail.reload()
    expect(task_detail.get_by_test_id("comment")).to_contain_text("レビュー完了\n次の工程へ進めます")


def test_comment_required(task_detail, db, seeded):
    task_detail.get_by_label("コメントを書く").fill("   ")
    task_detail.get_by_role("button", name="コメントを追加").click()
    expect(task_detail.get_by_role("alert")).to_have_text("コメントを入力してください")
    expect(task_detail.get_by_test_id("comment")).to_have_count(0)
    assert db.execute("SELECT id FROM comments WHERE task_id=%s", (seeded[1]["id"],)).fetchone() is None


def test_delete_comment(task_detail, commented, db):
    task_detail.reload()
    expect(task_detail.get_by_test_id("comment")).to_contain_text(commented["body"])
    task_detail.get_by_role("button", name="コメント1を削除", exact=True).click()
    dialog = task_detail.get_by_role("dialog", name="コメントを削除しますか？")
    expect(dialog).to_contain_text(commented["body"])
    dialog.get_by_role("button", name="削除する", exact=True).click()
    expect(task_detail.get_by_role("dialog")).to_have_count(0)
    expect(task_detail.get_by_test_id("comment")).to_have_count(0)
    expect(task_detail.get_by_role("status")).to_have_text("コメントを削除しました")
    assert db.execute("SELECT id FROM comments WHERE id=%s", (commented["id"],)).fetchone() is None


def test_cancel_comment_delete(task_detail, commented, db):
    task_detail.reload()
    task_detail.get_by_role("button", name="コメント1を削除", exact=True).click()
    task_detail.get_by_role("dialog").get_by_role("button", name="キャンセル").click()
    expect(task_detail.get_by_role("dialog")).to_have_count(0)
    expect(task_detail.get_by_test_id("comment")).to_contain_text(commented["body"])
    assert db.execute("SELECT body FROM comments WHERE id=%s", (commented["id"],)).fetchone()["body"] == commented["body"]


def test_comment_renders_plain_text(task_detail, db, seeded):
    body = '<img src=x onerror="window.commentInjected=true"> & <script>alert(1)</script>'
    task_detail.get_by_label("コメントを書く").fill(body)
    task_detail.get_by_role("button", name="コメントを追加").click()
    comment = task_detail.get_by_test_id("comment")
    expect(comment).to_contain_text(body)
    expect(comment.locator("img, script")).to_have_count(0)
    assert task_detail.evaluate("window.commentInjected") is None
    assert db.execute("SELECT body FROM comments WHERE task_id=%s", (seeded[1]["id"],)).fetchone()["body"] == body


def test_task_detail_project_isolation(page, base_url, api, sandbox, project, seeded, commented):
    response = api.post("/api/projects", json={"name": sandbox + "別プロジェクト"})
    response.raise_for_status()
    other = response.json()
    wrong_path = f"/api/projects/{other['id']}/tasks/{seeded[1]['id']}"
    assert api.get(wrong_path).status_code == 404
    assert api.get(wrong_path + "/comments").status_code == 404
    assert api.post(wrong_path + "/comments", json={"body": "誤った書き込み"}).status_code == 404
    assert api.delete(wrong_path + f"/comments/{commented['id']}").status_code == 404
    page.goto(f"{base_url}/projects/{other['id']}/tasks/{seeded[1]['id']}")
    expect(page.get_by_role("alert")).to_contain_text("タスクを取得できませんでした")
    expect(page.get_by_role("heading", name="A UI設計", exact=True)).to_have_count(0)
    comments = api.get(f"/api/projects/{project['id']}/tasks/{seeded[1]['id']}/comments")
    comments.raise_for_status()
    assert [comment["id"] for comment in comments.json()] == [commented["id"]]


def test_scroll_last_task_edit(long_detail, db, project):
    last = row(long_detail, "スクロールタスク 35")
    expect(last).not_to_be_in_viewport()
    last.scroll_into_view_if_needed()
    expect(last).to_be_in_viewport()
    assert long_detail.evaluate("window.scrollY") > 0
    last.get_by_role("button", name="スクロールタスク 35を編集", exact=True).click()
    dialog = long_detail.get_by_role("dialog")
    expect(dialog).to_be_in_viewport()
    dialog.get_by_label("タスクの説明").fill("末尾のタスクを更新")
    save_dialog(long_detail)
    expect(last).to_contain_text("末尾のタスクを更新")
    assert task_in_db(db, project, "スクロールタスク 35")["description"] == "末尾のタスクを更新"


def test_scroll_last_task_delete(long_detail, db, project):
    last = row(long_detail, "スクロールタスク 35")
    expect(last).not_to_be_in_viewport()
    last.scroll_into_view_if_needed()
    last.get_by_role("button", name="スクロールタスク 35を削除", exact=True).click()
    dialog = long_detail.get_by_role("dialog")
    expect(dialog).to_be_in_viewport()
    dialog.get_by_role("button", name="削除する", exact=True).click()
    expect(long_detail.get_by_test_id("task-row")).to_have_count(35)
    expect(last).to_have_count(0)
    assert task_in_db(db, project, "スクロールタスク 35") is None


def test_scroll_to_page_top(long_detail):
    button = long_detail.get_by_role("button", name="ページ先頭へ")
    button.scroll_into_view_if_needed()
    assert long_detail.evaluate("window.scrollY") > 0
    button.click()
    expect(long_detail.get_by_role("button", name="＋ タスクを追加")).to_be_in_viewport()
    assert long_detail.evaluate("window.scrollY") == 0


def test_horizontal_scroll_mobile(detail, db, project):
    detail.set_viewport_size({"width": 390, "height": 844})
    scroller = detail.locator(".table-scroll")
    scroller.scroll_into_view_if_needed()
    assert scroller.evaluate("el => el.scrollWidth > el.clientWidth")
    # 実際のホイール操作で横へ移動し、右端の操作を実行する。
    scroller.hover()
    detail.mouse.wheel(1000, 0)
    expect(scroller).to_have_js_property("scrollLeft", scroller.evaluate("el => el.scrollWidth - el.clientWidth"))
    button = detail.get_by_role("button", name="A UI設計を編集", exact=True)
    button.scroll_into_view_if_needed()
    expect(button).to_be_in_viewport()
    button.click()
    detail.get_by_role("dialog").get_by_label("タスク名").fill("A モバイルで更新")
    save_dialog(detail)
    assert task_in_db(db, project, "A モバイルで更新") is not None
    assert detail.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_dialog_scroll_small_viewport(detail, db, project):
    detail.set_viewport_size({"width": 390, "height": 480})
    detail.get_by_role("button", name="＋ タスクを追加").click()
    dialog = detail.get_by_role("dialog")
    dialog.get_by_label("タスク名").fill("小さい画面から保存")
    assert dialog.evaluate("el => el.scrollHeight > el.clientHeight")
    expect(dialog.get_by_role("button", name="保存する")).not_to_be_in_viewport()
    before = detail.evaluate("window.scrollY")
    dialog.hover()
    detail.mouse.wheel(0, 1000)
    dialog.get_by_label("期限").fill("2027-04-01")
    save_dialog(detail)
    assert task_in_db(db, project, "小さい画面から保存")["due_date"].isoformat() == "2027-04-01"
    assert detail.evaluate("document.body.style.overflow") != "hidden"
    assert abs(detail.evaluate("window.scrollY") - before) < 2


def test_comment_history_scroll(long_comments, db, seeded):
    history = long_comments.get_by_role("region", name="コメント履歴", exact=True)
    history.scroll_into_view_if_needed()
    first = long_comments.get_by_test_id("comment").first
    last = long_comments.get_by_test_id("comment").last
    expect(first).to_be_in_viewport()
    expect(last).not_to_be_in_viewport()
    before = long_comments.evaluate("window.scrollY")
    history.hover()
    long_comments.mouse.wheel(0, 3000)
    expect(last).to_be_in_viewport()
    assert history.evaluate("el => el.scrollTop") > 0
    assert abs(long_comments.evaluate("window.scrollY") - before) < 2
    last.get_by_role("button", name="コメント18を削除", exact=True).click()
    expect(long_comments.get_by_role("dialog", name="コメントを削除しますか？")).to_be_visible()
    long_comments.keyboard.press("Escape")
    expect(long_comments.get_by_role("dialog")).to_have_count(0)
    expect(last).to_be_in_viewport()
    expect(last.get_by_role("button")).to_be_focused()
    assert db.execute("SELECT count(*) AS n FROM comments WHERE task_id=%s", (seeded[1]["id"],)).fetchone()["n"] == 18
