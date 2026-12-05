"""Failure-oriented contracts: real API/DB, explicitly controlled response delivery."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse
from uuid import uuid4
from playwright.sync_api import expect
import pytest


def root(project):
    return f"/api/projects/{project['id']}"


@pytest.fixture
def workbench(page, base_url, project, seeded):
    page.goto(f"{base_url}/projects/{project['id']}/workbench")
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「」 3件')
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 0）')
    return page


def note_row(db, project):
    return db.execute('SELECT body,version FROM project_notes WHERE project_id=%s', (project['id'],)).fetchone()


def frame_barrier(page):
    # HTTP response receipt is not Angular rendering; yield actual browser frames.
    page.evaluate('() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))')


class DeliveryGate:
    """Fetch the real API response now, deliver it explicitly later.

    The marker only acknowledges our route handler, never application readiness.
    """
    def __init__(self, page, pattern, method='GET'):
        self.page, self.method, self.held, self.released = page, method, [], set()
        page.evaluate('window.__deliveryCount = 0')
        page.route(pattern, self.handle)

    def handle(self, route):
        if route.request.method != self.method:
            route.continue_()
            return
        response = route.fetch()
        self.held.append((route, response))
        self.page.evaluate('(n) => window.__deliveryCount = n', len(self.held))

    def wait(self, count):
        self.page.wait_for_function('(n) => window.__deliveryCount >= n', arg=count)
        assert len(self.held) >= count

    def release(self, index, status=None):
        route, response = self.held[index]
        with self.page.expect_response(lambda r: r.url == route.request.url and r.request.method == self.method) as delivered:
            if status:
                route.fulfill(status=status, json={'detail': 'injected delivery failure'})
            else:
                route.fulfill(response=response)
        delivered.value.finished()  # Headers alone do not prove the response body arrived.
        self.released.add(index)
        frame_barrier(self.page)

    def assert_drained(self):
        assert self.released == set(range(len(self.held))), 'Unreleased HTTP response'


def test_search_real_api_empty_and_reset(workbench, seeded):
    page = workbench
    page.get_by_label('タスクを検索', exact=True).fill('A UI')
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「A UI」 1件')
    expect(page.get_by_role('listitem')).to_have_attribute('data-task-id', seeded[1]['id'])
    page.get_by_label('タスクを検索', exact=True).fill('存在しない')
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「存在しない」 0件')
    expect(page.get_by_text('該当するタスクはありません', exact=True)).to_be_visible()
    page.get_by_label('タスクを検索', exact=True).fill('')
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「」 3件')


def test_search_old_visible_result_is_not_completion(workbench, project):
    page = workbench
    gate = DeliveryGate(page, '**' + root(project) + '/tasks?*')
    page.get_by_label('タスクを検索', exact=True).fill('A UI')
    gate.wait(1)
    # These weak checks pass even though this operation has no delivered response.
    expect(page.get_by_role('listitem')).to_have_count(3)
    expect(page.get_by_text('A UI設計', exact=True)).to_be_visible()
    expect(page.get_by_role('list', name='検索結果')).to_have_attribute('aria-busy', 'true')
    expect(page.get_by_test_id('search-state')).to_have_text('検索中：「A UI」')
    gate.release(0)
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「A UI」 1件')
    expect(page.get_by_role('listitem')).to_have_count(1)
    gate.assert_drained()


@pytest.mark.parametrize('older_status', [200, 503], ids=['old-success', 'old-error'])
def test_search_reversed_responses(workbench, project, seeded, older_status):
    page = workbench
    gate = DeliveryGate(page, '**' + root(project) + '/tasks?*')
    page.get_by_label('タスクを検索', exact=True).fill('A UI')
    gate.wait(1)
    page.get_by_label('タスクを検索', exact=True).fill('B API')
    gate.wait(2)
    gate.release(1)
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「B API」 1件')
    gate.release(0, status=503 if older_status == 503 else None)
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「B API」 1件')
    expect(page.get_by_role('listitem')).to_have_attribute('data-task-id', seeded[2]['id'])
    expect(page.get_by_role('alert')).to_have_count(0)
    gate.assert_drained()


def test_search_latest_failure_and_explicit_retry(workbench, project):
    page = workbench
    page.route('**' + root(project) + '/tasks?*', lambda route: route.fulfill(status=503, json={'detail': 'injected'}), times=1)
    page.get_by_label('タスクを検索', exact=True).fill('A UI')
    expect(page.get_by_test_id('search-state')).to_have_text('検索失敗：「A UI」')
    expect(page.get_by_role('alert')).to_have_text('検索できませんでした。再実行してください。')
    page.get_by_role('button', name='検索を再実行', exact=True).click()
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「A UI」 1件')
    expect(page.get_by_role('alert')).to_have_count(0)


def freeze(page):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    page.clock.install(time=now)
    page.clock.pause_at(now + timedelta(seconds=1))


def tick(page, milliseconds):
    page.clock.fast_forward(milliseconds)
    page.clock.run_for(20)  # Include Angular's scheduled rendering.


def test_search_debounce_uses_final_input(workbench, project):
    page = workbench
    freeze(page)
    requests = []
    page.on('request', lambda r: requests.append(r.url) if root(project) + '/tasks?' in r.url else None)
    page.get_by_label('タスクを検索', exact=True).fill('A')
    tick(page, 100)
    page.get_by_label('タスクを検索', exact=True).fill('B API')
    tick(page, 100)
    assert requests == []
    tick(page, 300)
    page.clock.resume()
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「B API」 1件')
    assert [parse_qs(urlparse(url).query)['q'] for url in requests] == [['B API']]


def test_autosave_real_api_and_reload(workbench, db, project):
    page = workbench
    page.get_by_label('共有メモ', exact=True).fill('最終本文 🚀\n二行目')
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 1）')
    assert note_row(db, project) == {'body': '最終本文 🚀\n二行目', 'version': 1}
    page.reload()
    expect(page.get_by_label('共有メモ', exact=True)).to_have_value('最終本文 🚀\n二行目')
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 1）')


def test_autosave_coalesces_input(workbench, db, project):
    page = workbench
    freeze(page)
    bodies = []
    page.on('request', lambda r: bodies.append(r.post_data_json) if r.method == 'PUT' and r.url.endswith('/notes') else None)
    page.get_by_label('共有メモ', exact=True).fill('途中')
    tick(page, 100)
    page.get_by_label('共有メモ', exact=True).fill('確定')
    tick(page, 100)
    assert bodies == []
    tick(page, 500)
    page.clock.resume()
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 1）')
    assert bodies == [{'body': '確定', 'version': 0}]
    assert note_row(db, project)['body'] == '確定'


def test_autosave_edits_during_inflight_save(workbench, db, project):
    page = workbench
    gate = DeliveryGate(page, '**' + root(project) + '/notes', method='PUT')
    page.get_by_label('共有メモ', exact=True).fill('第一稿')
    gate.wait(1)
    expect(page.get_by_test_id('save-state')).to_have_text('保存中')
    page.get_by_label('共有メモ', exact=True).fill('最終稿')
    assert note_row(db, project) == {'body': '第一稿', 'version': 1}
    gate.release(0)
    expect(page.get_by_test_id('save-state')).to_have_text('保存中')
    gate.wait(2)
    assert gate.held[1][0].request.post_data_json == {'body': '最終稿', 'version': 1}
    gate.release(1)
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 2）')
    assert note_row(db, project) == {'body': '最終稿', 'version': 2}
    gate.assert_drained()


def test_autosave_previous_success_does_not_prove_current_save(workbench, db, project):
    page = workbench
    page.get_by_label('共有メモ', exact=True).fill('保存済み本文')
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 1）')
    gate = DeliveryGate(page, '**' + root(project) + '/notes', method='PUT')
    page.get_by_label('共有メモ', exact=True).fill('次の本文')
    gate.wait(1)
    expect(page.get_by_test_id('auto-version')).to_have_text('版 1')
    expect(page.get_by_test_id('save-state')).to_have_text('保存中')
    gate.release(0)
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 2）')
    assert note_row(db, project) == {'body': '次の本文', 'version': 2}
    gate.assert_drained()


def test_autosave_conflict_preserves_both_authors(workbench, api, db, project):
    page = workbench
    response = api.put(root(project) + '/notes', json={'body': '他者の変更', 'version': 0})
    response.raise_for_status()
    page.get_by_label('共有メモ', exact=True).fill('自分の未保存本文')
    expect(page.get_by_test_id('save-state')).to_have_text('競合・未保存')
    expect(page.get_by_label('共有メモ', exact=True)).to_have_value('自分の未保存本文')
    expect(page.get_by_label('共有メモ', exact=True)).to_be_disabled()
    assert note_row(db, project) == {'body': '他者の変更', 'version': 1}
    page.get_by_role('button', name='サーバーのメモを再取得', exact=True).click()
    expect(page.get_by_label('共有メモ', exact=True)).to_have_value('他者の変更')
    page.get_by_label('共有メモ', exact=True).fill('統合済み本文')
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 2）')
    assert note_row(db, project)['body'] == '統合済み本文'


@pytest.mark.parametrize('failure', ['http503', 'disconnect'])
def test_autosave_failure_requires_explicit_retry(workbench, db, project, failure):
    page = workbench
    def fail(route):
        if route.request.method != 'PUT':
            route.continue_()
        elif failure == 'disconnect':
            route.abort('connectionfailed')
        else:
            route.fulfill(status=503, json={'detail': 'injected'})
    page.route('**' + root(project) + '/notes', fail, times=1)
    page.get_by_label('共有メモ', exact=True).fill('失敗後も残す本文')
    expect(page.get_by_test_id('save-state')).to_have_text('保存失敗・未保存')
    assert note_row(db, project) is None
    expect(page.get_by_label('共有メモ', exact=True)).to_have_value('失敗後も残す本文')
    page.get_by_role('region', name='メモの自動保存').get_by_role('button', name='保存する', exact=True).click()
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 1）')
    assert note_row(db, project) == {'body': '失敗後も残す本文', 'version': 1}


@pytest.fixture
def many_tasks(db, project):
    rows = []
    with db.transaction():
        for index in range(80):
            task_id = str(uuid4())
            db.execute('INSERT INTO tasks(id,project_id,title,description) VALUES (%s,%s,%s,%s)',
                       (task_id, project['id'], f'仮想 {index:03}', f'説明 {index:03}'))
            rows.append(task_id)
    return rows


def test_virtual_list_off_dom_target(page, base_url, project, many_tasks, db):
    page.goto(f"{base_url}/projects/{project['id']}/workbench")
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「」 80件')
    expect(page.get_by_role('listitem')).to_have_count(8)
    target = page.locator(f'[data-task-id="{many_tasks[-1]}"]')
    expect(target).to_have_count(0)
    page.get_by_role('list', name='検索結果').evaluate('(node) => node.scrollTop = node.scrollHeight')
    expect(target).to_be_visible()
    expect(target).to_have_attribute('aria-posinset', '80')
    expect(target).to_have_attribute('aria-setsize', '80')
    target.get_by_role('button', name='編集', exact=True).click()
    dialog = page.get_by_role('dialog', name='タスクを編集')
    dialog.get_by_label('タスク名', exact=True).fill('末尾を更新')
    dialog.get_by_role('button', name='保存する', exact=True).click()
    expect(dialog).to_have_count(0)
    assert db.execute('SELECT title FROM tasks WHERE id=%s', (many_tasks[-1],)).fetchone()['title'] == '末尾を更新'
    assert db.execute('SELECT title FROM tasks WHERE id=%s', (many_tasks[0],)).fetchone()['title'] == '仮想 000'


def test_duplicate_titles_and_save_buttons_are_scoped(page, base_url, project, seeded, db):
    db.execute('UPDATE tasks SET title=%s WHERE project_id=%s', ('同名タスク', project['id']))
    page.goto(f"{base_url}/projects/{project['id']}/workbench")
    expect(page.get_by_role('listitem')).to_have_count(3)
    target_id = max(task['id'] for task in seeded)
    page.locator(f'[data-task-id="{target_id}"]').get_by_role('button', name='編集', exact=True).click()
    dialog = page.get_by_role('dialog', name='タスクを編集')
    expect(dialog).to_be_visible()
    assert page.locator('button').filter(has_text='保存する').count() == 2
    dialog.get_by_label('タスク名', exact=True).fill('このIDだけ変更')
    dialog.get_by_role('button', name='保存する', exact=True).click()
    expect(dialog).to_have_count(0)
    assert db.execute('SELECT title FROM tasks WHERE id=%s', (target_id,)).fetchone()['title'] == 'このIDだけ変更'
    assert db.execute('SELECT count(*) AS n FROM tasks WHERE project_id=%s AND title=%s',
                      (project['id'], '同名タスク')).fetchone()['n'] == 2
    assert note_row(db, project) is None


def test_dialog_keyboard_cancel_restores_focus(workbench, seeded, db):
    page = workbench
    opener = page.locator(f'[data-task-id="{seeded[1]["id"]}"]').get_by_role('button', name='編集')
    opener.click()
    dialog = page.get_by_role('dialog', name='タスクを編集')
    field = dialog.get_by_label('タスク名', exact=True)
    expect(field).to_be_focused()
    field.fill('保存しない')
    dialog.get_by_role('button', name='保存する', exact=True).focus()
    page.keyboard.press('Tab')
    expect(field).to_be_focused()
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    expect(opener).to_be_focused()
    assert db.execute('SELECT title FROM tasks WHERE id=%s', (seeded[1]['id'],)).fetchone()['title'] == 'A UI設計'


def test_dialog_validation_and_server_failure(workbench, project, seeded, db):
    page = workbench
    page.locator(f'[data-task-id="{seeded[1]["id"]}"]').get_by_role('button', name='編集').click()
    dialog = page.get_by_role('dialog', name='タスクを編集')
    dialog.get_by_label('タスク名', exact=True).fill(' ')
    dialog.get_by_role('button', name='保存する', exact=True).click()
    expect(dialog.get_by_role('alert')).to_have_text('タスク名を入力してください')
    page.route('**' + root(project) + '/tasks/' + seeded[1]['id'],
               lambda route: route.fulfill(status=503, json={'detail': 'injected'}), times=1)
    dialog.get_by_label('タスク名', exact=True).fill('更新できない')
    dialog.get_by_role('button', name='保存する', exact=True).click()
    expect(dialog.get_by_role('alert')).to_have_text('タスクを保存できませんでした。')
    assert db.execute('SELECT title FROM tasks WHERE id=%s', (seeded[1]['id'],)).fetchone()['title'] == 'A UI設計'
    dialog.get_by_role('button', name='キャンセル', exact=True).click()
    expect(dialog).to_have_count(0)


def test_storage_reload_and_same_context_tab_sync(workbench, context, base_url, project):
    page = workbench
    other = context.new_page()
    try:
        other.goto(f"{base_url}/projects/{project['id']}/workbench")
        checkbox = other.get_by_label('説明を表示', exact=True)
        expect(checkbox).to_be_checked()
        page.get_by_label('説明を表示', exact=True).uncheck()
        expect(checkbox).not_to_be_checked()
        page.reload()
        expect(page.get_by_label('説明を表示', exact=True)).not_to_be_checked()
        other.get_by_label('説明を表示', exact=True).check()
        expect(page.get_by_label('説明を表示', exact=True)).to_be_checked()
    finally:
        other.close()


def test_storage_isolated_by_project_and_context(workbench, browser, context, base_url, project, api, sandbox):
    page = workbench
    page.get_by_label('説明を表示', exact=True).uncheck()
    response = api.post('/api/projects', json={'name': sandbox + '別project'})
    response.raise_for_status()
    another = response.json()
    tab, isolated = context.new_page(), browser.new_context()
    try:
        tab.goto(f"{base_url}/projects/{another['id']}/workbench")
        expect(tab.get_by_label('説明を表示', exact=True)).to_be_checked()
        clean = isolated.new_page()
        clean.goto(f"{base_url}/projects/{project['id']}/workbench")
        expect(clean.get_by_label('説明を表示', exact=True)).to_be_checked()
        expect(page.get_by_label('説明を表示', exact=True)).not_to_be_checked()
    finally:
        tab.close()
        isolated.close()


def test_storage_unavailable_keeps_view_usable(page, base_url, project, seeded):
    page.add_init_script("""for (const method of ['getItem', 'setItem']) {
      Storage.prototype[method] = () => { throw new DOMException('blocked', 'SecurityError'); };
    }""")
    page.goto(f"{base_url}/projects/{project['id']}/workbench")
    expect(page.get_by_test_id('search-state')).to_have_text('検索完了：「」 3件')
    checkbox = page.get_by_label('説明を表示', exact=True)
    checkbox.uncheck()
    expect(checkbox).not_to_be_checked()
    expect(page.get_by_text('画面を整理する', exact=True)).to_have_count(0)
    checkbox.check()
    expect(page.get_by_text('画面を整理する', exact=True)).to_be_visible()


@pytest.mark.parametrize('accept', [False, True], ids=['stay', 'discard'])
def test_unsaved_navigation_and_timer_cleanup(workbench, base_url, project, db, accept):
    page = workbench
    freeze(page)
    mutations = []
    page.on('request', lambda r: mutations.append(r.url) if r.method == 'PUT' and r.url.endswith('/notes') else None)
    page.get_by_label('共有メモ', exact=True).fill('移動前の未保存本文')
    tick(page, 0)
    dialogs = []
    def answer(dialog):
        dialogs.append(dialog.message)
        dialog.accept() if accept else dialog.dismiss()
    page.once('dialog', answer)
    page.get_by_role('link', name='← タスク一覧', exact=True).click()
    tick(page, 0)
    assert dialogs == ['未保存のメモがあります。移動しますか？']
    if accept:
        expect(page).to_have_url(f"{base_url}/projects/{project['id']}")
        tick(page, 1000)
        assert mutations == []
        assert note_row(db, project) is None
    else:
        expect(page).to_have_url(f"{base_url}/projects/{project['id']}/workbench")
        expect(page.get_by_label('共有メモ', exact=True)).to_have_value('移動前の未保存本文')
        tick(page, 500)
        page.clock.resume()
        expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 1）')
        assert note_row(db, project)['body'] == '移動前の未保存本文'


def test_navigation_entry_from_project(detail, project, base_url):
    detail.get_by_role('link', name='高度なタスク作業', exact=True).click()
    expect(detail).to_have_url(f"{base_url}/projects/{project['id']}/workbench")
    expect(detail.get_by_test_id('search-state')).to_have_text('検索完了：「」 3件')


def test_notes_initial_failure_and_reload_recovery(page, base_url, project):
    page.route('**' + root(project) + '/notes', lambda route: route.fulfill(status=503, json={'detail': 'injected'}), times=1)
    page.goto(f"{base_url}/projects/{project['id']}/workbench")
    expect(page.get_by_test_id('save-state')).to_have_text('読込失敗')
    expect(page.get_by_label('共有メモ', exact=True)).to_be_disabled()
    page.get_by_role('button', name='サーバーのメモを再取得', exact=True).click()
    expect(page.get_by_test_id('save-state')).to_have_text('保存済み（版 0）')
    expect(page.get_by_label('共有メモ', exact=True)).to_be_enabled()
    expect(page.get_by_role('alert')).to_have_count(0)
