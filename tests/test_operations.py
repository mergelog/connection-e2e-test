"""100 distinct operational contracts over browser, API, DB and real mock HTTP."""
import csv
import io
import re
import time
from uuid import uuid4
from playwright.sync_api import expect
import pytest

HEADER = 'title,description,status,priority,due_date\r\n'


def root(project):
    return f"/api/projects/{project['id']}"


def tasks(db, project):
    return db.execute('SELECT * FROM tasks WHERE project_id=%s ORDER BY created_at,id', (project['id'],)).fetchall()


@pytest.fixture
def operations(page, base_url, project):
    page.goto(f"{base_url}/projects/{project['id']}/operations")
    expect(page.get_by_role('button', name='メモを保存', exact=True)).to_be_enabled()
    return page


def start_external(page, scenario):
    source = scenario + '-' + uuid4().hex
    page.get_by_label('カタログID', exact=True).fill(source)
    page.get_by_role('button', name='外部から取り込む', exact=True).click()
    return source


def notice(page, text):
    expect(page.get_by_role('status').filter(has_text=text)).to_be_visible(timeout=10000)


def upload(page, content):
    page.get_by_label('CSVファイル', exact=True).set_input_files(
        {'name': 'tasks.csv', 'mimeType': 'text/csv', 'buffer': content.encode()})
    page.get_by_role('button', name='CSVを取り込む', exact=True).click()


@pytest.mark.parametrize('scenario', ['normal', 'empty', 'unicode', 'html', 'quotes', 'multiline',
                                      'long', 'low', 'high', 'done', 'doing', 'many'])
def test_external_success(operations, db, project, scenario):
    source = start_external(operations, scenario)
    count = 0 if scenario == 'empty' else 40 if scenario == 'many' else 1
    notice(operations, f'{count}件を取り込みました')
    rows = tasks(db, project)
    if scenario == 'many':
        rows.sort(key=lambda row: row['title'])
    assert len(rows) == count
    assert all(row['description'] == source for row in rows)
    if rows:
        title = {'unicode': '日本語 🚀 café', 'html': '<b>安全</b>', 'quotes': '引用 " と ,',
                 'multiline': '第一行\n第二行', 'long': '長' * 150,
                 'many': '外部 000'}.get(scenario, '外部タスク')
        assert rows[0]['title'] == title
        assert rows[0]['status'] == (scenario if scenario in ['doing', 'done'] else 'todo')
        assert rows[0]['priority'] == (scenario if scenario in ['low', 'high'] else 'medium')
        expect(operations.get_by_text(title, exact=True)).to_be_visible()
    assert db.execute('SELECT count(*) AS n FROM external_imports WHERE project_id=%s',
                      (project['id'],)).fetchone()['n'] == 1


@pytest.mark.parametrize('scenario', ['http401', 'http403', 'http404', 'http429', 'http500',
                                      'http503', 'json', 'shape', 'duplicate', 'oversize'])
def test_external_failure_is_atomic(operations, db, project, scenario):
    start_external(operations, scenario)
    expect(operations.get_by_role('alert')).to_contain_text(
        '外部サービスエラー' if scenario.startswith('http') else 'データ形式')
    expect(operations.get_by_role('button', name='外部から取り込む', exact=True)).to_be_enabled()
    assert tasks(db, project) == []
    assert db.execute('SELECT count(*) AS n FROM external_imports WHERE project_id=%s',
                      (project['id'],)).fetchone()['n'] == 0


@pytest.mark.parametrize('scenario', ['retry429', 'retry500', 'retry503'])
def test_external_manual_retry(operations, db, project, scenario):
    start_external(operations, scenario)
    expect(operations.get_by_role('alert')).to_contain_text('再試行できます')
    operations.get_by_role('button', name='外部から取り込む', exact=True).click()
    notice(operations, '1件を取り込みました')
    expect(operations.get_by_role('alert')).to_have_count(0)
    assert len(tasks(db, project)) == 1


@pytest.mark.slow
@pytest.mark.parametrize('scenario', ['slow', 'timeout', 'navigate', 'double'])
def test_external_long_running(operations, page, base_url, api, db, project, scenario):
    start = time.monotonic()
    source = start_external(operations, scenario)
    button = operations.get_by_role('button', name='外部から取り込む', exact=True)
    expect(button).to_be_disabled()
    expect(operations.get_by_label('カタログID', exact=True)).to_be_disabled()
    if scenario == 'navigate':
        operations.get_by_role('link', name='← タスク一覧', exact=True).click()
        expect(page.get_by_role('heading', name=project['name'], exact=True)).to_be_visible()
        # Cancellation in the browser does not roll back server work. Concurrent
        # retry must still commit exactly once.
        api.post(root(project) + '/external-import', json={'source': source}).raise_for_status()
        assert len(tasks(db, project)) == 1
        page.goto(f"{base_url}/projects/{project['id']}/operations")
        expect(page.get_by_label('カタログID', exact=True)).to_have_value('')
        expect(page.get_by_role('status')).to_have_count(0)
    elif scenario == 'timeout':
        expect(operations.get_by_role('alert')).to_contain_text('応答しません', timeout=10000)
        assert 4.5 <= time.monotonic() - start < 12
        assert tasks(db, project) == []
        expect(button).to_be_enabled()
    else:
        if scenario == 'double':
            button.evaluate('(button) => { button.click(); button.click(); }')
        notice(operations, '1件を取り込みました')
        assert time.monotonic() - start >= 2.8
        assert len(tasks(db, project)) == 1


@pytest.mark.parametrize('scenario', ['normal', 'many', 'unicode'])
def test_external_repeat_is_idempotent(operations, db, project, scenario):
    start_external(operations, scenario)
    notice(operations, '件を取り込みました')
    before = tasks(db, project)
    operations.get_by_role('button', name='外部から取り込む', exact=True).click()
    notice(operations, '取り込み済みです')
    assert tasks(db, project) == before


@pytest.mark.parametrize('scenario', ['normal', 'retry503'])
def test_external_project_isolation(operations, api, db, project, sandbox, scenario):
    other = api.post('/api/projects', json={'name': sandbox + 'other'}).json()
    source = start_external(operations, scenario)
    if scenario.startswith('retry'):
        expect(operations.get_by_role('alert')).to_be_visible()
        operations.get_by_role('button', name='外部から取り込む', exact=True).click()
    notice(operations, '1件を取り込みました')
    response = api.post(root(other) + '/external-import', json={'source': source})
    if scenario.startswith('retry'):
        assert response.status_code == 502
        response = api.post(root(other) + '/external-import', json={'source': source})
    assert response.status_code == 200
    assert len(tasks(db, project)) == len(tasks(db, other)) == 1


CSV_VALUES = [
    ('ascii', 'Simple task', '', 'todo', 'medium', ''),
    ('unicode', '日本語 🚀', '多言語 café', 'doing', 'high', ''),
    ('comma', 'a,b', 'c,d', 'done', 'low', ''),
    ('quote', 'a"b', 'c"d', 'todo', 'low', ''),
    ('newline', 'first\nsecond', 'line1\nline2', 'doing', 'medium', ''),
    ('html', '<img src=x onerror=alert(1)>', '<script>1</script>', 'done', 'high', ''),
    ('date', '期限', '', 'todo', 'high', '2028-02-29'),
    ('max-title', 'T' * 150, '', 'doing', 'low', ''),
    ('max-description', '説明', 'D' * 2000, 'done', 'medium', ''),
    ('bom', 'BOM対応', '先頭のBOM', 'todo', 'medium', ''),
]


@pytest.mark.parametrize('case,title,description,status,priority,due', CSV_VALUES, ids=[v[0] for v in CSV_VALUES])
def test_csv_roundtrip_download(operations, db, project, case, title, description, status, priority, due):
    stream = io.StringIO(newline='')
    csv.writer(stream).writerows([['title', 'description', 'status', 'priority', 'due_date'],
                                 [title, description, status, priority, due]])
    upload(operations, ('\ufeff' if case == 'bom' else '') + stream.getvalue())
    notice(operations, '1件を取り込みました')
    row = tasks(db, project)[0]
    assert (row['title'], row['description'], row['status'], row['priority']) == (title, description, status, priority)
    with operations.expect_download() as pending:
        operations.get_by_role('link', name='CSVをダウンロード', exact=True).click()
    download = pending.value
    assert download.suggested_filename == 'tasks.csv'
    with open(download.path(), newline='') as file:
        exported = list(csv.DictReader(file))
    assert exported == [dict(title=title, description=description, status=status, priority=priority, due_date=due)]


BAD_CSV = [
    ('header', 'name\nwrong\n'), ('no-rows', HEADER),
    ('empty-title', HEADER + ',,todo,medium,\r\n'),
    ('long-title', HEADER + 'x' * 151 + ',,todo,medium,\r\n'),
    ('status', HEADER + 'task,,invalid,medium,\r\n'),
    ('priority', HEADER + 'task,,todo,urgent,\r\n'),
    ('date', HEADER + 'task,,todo,medium,2027-02-29\r\n'),
    ('columns', HEADER + 'task,,todo,medium,,extra\r\n'),
    ('partial', HEADER + 'valid,,todo,medium,\r\ninvalid,,oops,medium,\r\n'),
    ('too-many', HEADER + 'task,,todo,medium,\r\n' * 101),
]


@pytest.mark.parametrize('case,content', BAD_CSV, ids=[v[0] for v in BAD_CSV])
def test_csv_invalid_rolls_back(operations, db, project, case, content):
    upload(operations, content)
    expect(operations.get_by_role('alert')).to_contain_text('CSVの列・値')
    assert tasks(db, project) == []


@pytest.mark.parametrize('status', ['todo', 'doing', 'done'])
@pytest.mark.parametrize('count', [1, 2, 3])
def test_batch_status(operations, db, project, seeded, status, count):
    operations.reload()
    expect(operations.get_by_role('checkbox')).to_have_count(3)
    before = {row['id']: row['status'] for row in tasks(db, project)}
    ids = set()
    for task in seeded[:count]:
        operations.get_by_label(task['title'], exact=True).check()
        ids.add(task['id'])
    operations.get_by_label('変更先ステータス', exact=True).select_option(status)
    operations.get_by_role('button', name='選択タスクを更新', exact=True).click()
    notice(operations, f'{count}件を更新しました')
    for row in tasks(db, project):
        assert row['status'] == (status if str(row['id']) in ids else before[row['id']])
    assert operations.get_by_role('checkbox', checked=True).count() == 0


@pytest.mark.parametrize('case', ['foreign', 'missing', 'empty', 'duplicate', 'invalid-status'])
def test_batch_rejects_invalid_atomically(operations, api, db, project, seeded, sandbox, case):
    ids = [seeded[0]['id']]
    status = 'done'
    if case == 'foreign':
        other = api.post('/api/projects', json={'name': sandbox + 'foreign'}).json()
        foreign = api.post(root(other) + '/tasks', json={'title': '別プロジェクト'}).json()
        ids.append(foreign['id'])
    elif case == 'missing':
        ids.append(str(uuid4()))
    elif case == 'empty':
        ids = []
    elif case == 'duplicate':
        ids *= 2
    else:
        status = 'broken'
    before = tasks(db, project)
    response = operations.request.post(root(project) + '/batch-status', data={'ids': ids, 'status': status})
    assert response.status == (404 if case in ['foreign', 'missing'] else 422)
    assert tasks(db, project) == before


@pytest.mark.parametrize('value', ['', '短いメモ', '複数\n行', '<script>alert(1)</script>', '引用 " と ,',
                                   '絵文字 🚀 café', ' ' * 10, '長' * 2000],
                         ids=['empty', 'short', 'multiline', 'html', 'quote', 'unicode', 'spaces', 'maximum'])
def test_notes_persist(operations, db, project, value):
    operations.get_by_label('メモ', exact=True).fill(value)
    operations.get_by_role('button', name='メモを保存', exact=True).click()
    notice(operations, 'メモを保存しました')
    assert db.execute('SELECT body,version FROM project_notes WHERE project_id=%s',
                      (project['id'],)).fetchone() == {'body': value, 'version': 1}
    operations.reload()
    expect(operations.get_by_label('メモ', exact=True)).to_have_value(value)
    expect(operations.get_by_test_id('note-version')).to_have_text('版 1')


@pytest.mark.parametrize('case', ['initial', 'existing', 'recover'])
def test_notes_conflict_between_tabs(operations, context, base_url, api, db, project, case):
    if case == 'existing':
        api.put(root(project) + '/notes', json={'body': '最初の版', 'version': 0}).raise_for_status()
        operations.reload()
        expect(operations.get_by_test_id('note-version')).to_have_text('版 1')
    other = context.new_page()
    other.goto(f"{base_url}/projects/{project['id']}/operations")
    expect(other.get_by_role('button', name='メモを保存', exact=True)).to_be_enabled()
    operations.get_by_label('メモ', exact=True).fill('先に保存')
    operations.get_by_role('button', name='メモを保存', exact=True).click()
    notice(operations, 'メモを保存しました')
    other.get_by_label('メモ', exact=True).fill('古い版からの下書き')
    other.get_by_role('button', name='メモを保存', exact=True).click()
    expect(other.get_by_role('alert')).to_contain_text('別の画面で更新')
    expect(other.get_by_label('メモ', exact=True)).to_have_value('古い版からの下書き')
    assert db.execute('SELECT body FROM project_notes WHERE project_id=%s', (project['id'],)).fetchone()['body'] == '先に保存'
    if case == 'recover':
        other.get_by_role('button', name='メモを再取得', exact=True).click()
        expect(other.get_by_label('メモ', exact=True)).to_have_value('先に保存')
        other.get_by_label('メモ', exact=True).fill('競合解消後')
        other.get_by_role('button', name='メモを保存', exact=True).click()
        notice(other, 'メモを保存しました')
    other.close()


@pytest.mark.instant
@pytest.mark.parametrize('case', ['source-empty', 'source-spaces', 'csv-missing', 'batch-empty',
                                 'source-reset', 'csv-reset', 'batch-reset', 'notes-limit'])
def test_instant_local_validation(operations, case):
    requests = []
    operations.on('request', lambda request: requests.append(request) if request.method == 'POST' else None)
    if case.startswith('source'):
        operations.get_by_label('カタログID', exact=True).fill(' ' if case == 'source-spaces' else '')
        if case == 'source-reset':
            operations.get_by_label('カタログID', exact=True).fill('draft')
            operations.get_by_label('カタログID', exact=True).fill('')
        operations.get_by_role('button', name='外部から取り込む', exact=True).click()
        expect(operations.get_by_role('alert')).to_have_text('カタログIDを入力してください')
    elif case.startswith('csv'):
        operations.get_by_role('button', name='CSVを取り込む', exact=True).click()
        if case == 'csv-reset':
            operations.get_by_label('CSVファイル', exact=True).set_input_files([])
            operations.get_by_role('button', name='CSVを取り込む', exact=True).click()
        expect(operations.get_by_role('alert')).to_have_text('CSVファイルを選択してください')
    elif case.startswith('batch'):
        if case == 'batch-reset':
            operations.get_by_label('変更先ステータス', exact=True).select_option('doing')
        operations.get_by_role('button', name='選択タスクを更新', exact=True).click()
        expect(operations.get_by_role('alert')).to_have_text('タスクを選択してください')
    else:
        assert operations.get_by_label('メモ', exact=True).get_attribute('maxlength') == '2000'
        operations.get_by_label('メモ', exact=True).fill('X' * 2001)
        expect(operations.get_by_label('メモ', exact=True)).to_have_value('X' * 2000)
    assert requests == []


@pytest.mark.parametrize('case', ['from-detail', 'reload', 'back'])
def test_operations_navigation(page, base_url, project, case):
    page.goto(f"{base_url}/projects/{project['id']}")
    page.get_by_role('link', name='プロジェクトの運用', exact=True).click()
    expect(page.get_by_role('heading', name='プロジェクトの運用', exact=True)).to_be_visible()
    if case == 'reload':
        page.reload()
        expect(page.get_by_role('button', name='メモを保存', exact=True)).to_be_enabled()
    elif case == 'back':
        page.get_by_role('link', name='← タスク一覧', exact=True).click()
        expect(page.get_by_role('heading', name=project['name'], exact=True)).to_be_visible()


@pytest.mark.parametrize('scenario', ['normal', pytest.param('slow', marks=pytest.mark.slow)])
def test_external_concurrent_tabs(operations, context, base_url, db, project, scenario):
    source = scenario + '-' + uuid4().hex
    other = context.new_page()
    other.goto(f"{base_url}/projects/{project['id']}/operations")
    expect(other.get_by_role('button', name='メモを保存', exact=True)).to_be_enabled()
    for tab in [operations, other]:
        tab.get_by_label('カタログID', exact=True).fill(source)
        tab.get_by_role('button', name='外部から取り込む', exact=True).click()
    for tab in [operations, other]:
        # The initially enabled button can still be visible before Angular
        # renders the click. Wait for the operation's final result instead.
        expect(tab.get_by_role('status')).to_have_text(
            re.compile(r'^(1件を取り込みました|取り込み済みです)$'), timeout=10000)
    messages = [tab.get_by_role('status').inner_text() for tab in [operations, other]]
    assert sorted(messages) == sorted(['1件を取り込みました', '取り込み済みです'])
    assert len(tasks(db, project)) == 1
    other.close()


@pytest.mark.parametrize('case', ['clear-saved', 'isolation', 'discard-draft'])
def test_notes_lifecycle(operations, api, db, project, sandbox, case):
    operations.get_by_label('メモ', exact=True).fill('保存したメモ')
    operations.get_by_role('button', name='メモを保存', exact=True).click()
    notice(operations, 'メモを保存しました')
    if case == 'clear-saved':
        operations.get_by_label('メモ', exact=True).fill('')
        operations.get_by_role('button', name='メモを保存', exact=True).click()
        expect(operations.get_by_test_id('note-version')).to_have_text('版 2')
        assert db.execute('SELECT body FROM project_notes WHERE project_id=%s', (project['id'],)).fetchone()['body'] == ''
    elif case == 'isolation':
        other = api.post('/api/projects', json={'name': sandbox + 'notes'}).json()
        response = operations.request.get(root(other) + '/notes')
        assert response.json() == {'body': '', 'version': 0}
    else:
        operations.get_by_label('メモ', exact=True).fill('未保存の下書き')
        operations.get_by_role('button', name='メモを再取得', exact=True).click()
        expect(operations.get_by_label('メモ', exact=True)).to_have_value('保存したメモ')


def test_csv_maximum_batch(operations, db, project):
    upload(operations, HEADER + ''.join(f'task-{i},,todo,medium,\r\n' for i in range(100)))
    notice(operations, '100件を取り込みました')
    assert len(tasks(db, project)) == 100
    expect(operations.get_by_role('checkbox')).to_have_count(100)


@pytest.mark.parametrize('content', [HEADER + 'missing,columns\r\n',
                                    HEADER + '"unclosed,,todo,medium,\r\n',
                                    HEADER + 'title,' + 'D' * 2001 + ',todo,medium,\r\n'],
                         ids=['missing-column', 'broken-quote', 'long-description'])
def test_csv_malformed(operations, db, project, content):
    upload(operations, content)
    expect(operations.get_by_role('alert')).to_contain_text('CSVの列・値')
    assert tasks(db, project) == []


def test_csv_download_is_project_scoped(operations, api, db, project, sandbox):
    other = api.post('/api/projects', json={'name': sandbox + 'export'}).json()
    api.post(root(other) + '/tasks', json={'title': '漏れてはいけない'}).raise_for_status()
    with operations.expect_download() as pending:
        operations.get_by_role('link', name='CSVをダウンロード', exact=True).click()
    with open(pending.value.path(), newline='') as file:
        assert list(csv.DictReader(file)) == []
