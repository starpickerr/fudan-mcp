from contextlib import nullcontext
import io
from unittest.mock import Mock, patch
import pytest

from tests.test_compatibility import BASE, _service, _settings
from elearning_mcp.gradebook import read_page
from elearning_mcp.errors import SyncError


@pytest.fixture
def school(tmp_path):
    service, canvas = _service(tmp_path)
    service.save_settings(_settings())
    return service, canvas


def test_grades_no_totals_or_window(school):
    service, canvas = school
    page = Mock(url=BASE + '/courses/42/grades')
    def row(key, visible):
        return dict(id='submission_'+key, title='同名', score=visible, cell=visible, graded=True)
    page.evaluate.return_value = dict(graded=None, rows=[row('2', '0 / 100'), row('8', '讲师未发布此评分 / 20')])
    book = read_page(page, BASE, 42, lambda: None)
    item = canvas.rows['assignments'][0]
    item.update(name='同名', updated_at='2025-01-01T00:00:00Z', quiz_id=3)
    item['submission'].update(late=True, graded_at='2025-02-01T00:00:00Z')
    canvas.rows['assignments'].append(dict(id=8, name='同名', submission=dict(workflow_state='graded', score=19)))
    with patch('elearning_mcp.source.grade_reader', return_value=nullcontext(lambda _: book)):
        result = service.fetch(view='grades', query='同名')
        rows = {x['source_id']:x['payload'] for x in result['source_items']}
        assert len(rows) == 2 and 'cursors' not in result
        assert rows['42:grade:2']['item_type'] == 'quiz'
        assert rows['42:grade:2']['score'] == 0 and rows['42:grade:2']['late']
        assert rows['42:grade:8']['score'] is None
        assert rows['42:grade:8']['grading_status'] == '教师未发布'
        assert service.fetch(view='grades', item_type='quiz')['total'] == 1
        assert service.fetch(view='grades', item_id='8')['total'] == 1
    with pytest.raises(ValueError):
        service.fetch(view='grades', cursors={})


def test_todos_merge_sort_and_distinguish_dates(school):
    service, canvas = school
    def pending(i, **fields):
        return dict(id=i, name=str(i), submission={'workflow_state':'unsubmitted'}, **fields)
    canvas.rows['assignments'] += [pending(5), pending(6, due_at='2026-09-09T18:00:00Z'),
        pending(7, due_at='2026-08-01T00:00:00Z', lock_at='2026-10-01T00:00:00Z'),
        pending(8, due_at='2026-08-01T00:00:00Z', locked_for_user=False, submission_types=['online_upload']),
        pending(9, lock_at='2026-08-01T00:00:00Z')]
    canvas.rows['quizzes'][0].update(assignment_id=6, question_count=3)
    result = service.fetch(view='todo')
    rows = [x['payload'] for x in result['source_items']]
    assert len(rows) == 5 and rows[0]['item_id'] == '6'
    assert rows[0]['item_type'] == 'quiz' and '题目数：3' in rows[0]['body']
    assert {x['item_id']: x['availability'] for x in rows} == {
        '5':'无截止日期','6':'待提交','7':'已逾期，补交待确认','8':'可补交','9':'已关闭'}
    assert service.fetch(view='todo', limit=2)['next_offset'] == 2


def test_publication_cursor_and_retry(school):
    service, canvas = school
    sub = canvas.rows['assignments'][0]['submission']
    sub.update(workflow_state='pending_review', score=23)
    def run(cursor):
        return service.fetch(cursors=cursor, resource_types=['grade'])
    base = run({})
    assert not base['source_items']
    sub.update(workflow_state='graded', score=0)
    zero = run(base['cursors'])
    assert zero['source_items'][0]['payload']['score'] == 0
    service.fetch(view='grades')
    assert run(base['cursors'])['source_items'] == zero['source_items']
    sub.update(score=85)
    updated = run(zero['cursors'])
    assert updated['source_items'][0]['payload']['previous_grade']['score'] == 0
    assert not run(updated['cursors'])['source_items']


def test_deadline_change_and_notice_link(school):
    service, canvas = school
    def run(cursors):
        return service.fetch(cursors=cursors, resource_types=['assignment','announcement'])
    item = canvas.rows['assignments'][0]
    item.update(submission={'workflow_state':'unsubmitted'})
    first = run({})
    item['due_at'] = '2026-09-13T12:00:00Z'
    canvas.rows['discussion_topics'][0].update(message='<a href="/courses/42/assignments/2">延期</a>')
    result = run(first['cursors'])
    rows = {x['payload']['resource_type']:x['payload'] for x in result['source_items']}
    assert rows['assignment']['previous_due_at'] == '2026-09-10T12:00:00Z'
    assert rows['announcement']['related_entities'] == ['42:assignment:2']
    assert '2026-09-13' in rows['announcement']['body']
    assert not run(result['cursors'])['source_items']


def test_files_in_module_order(school):
    service, canvas = school
    canvas.rows.update(modules=[dict(id=9,name='第一周')],items=[dict(type='File',content_id=5)]*2)
    result = service.list_files(by_module=True)
    assert [r['file_id'] for r in result['files']] == ['5','4']
    assert result['files'][0]['modules'] == ['第一周']
    assert result['files'][1]['modules'] == []


def test_read_file_scoped_and_paged(school):
    service, canvas = school
    buf = ('资料'*15000).encode()
    canvas.get = Mock(return_value=({'id':4, 'filename':'test.txt','size':len(buf),'url':BASE+'/files/4/download'},None))
    canvas.open.side_effect = lambda *a,**kw: io.BytesIO(buf)
    first = service.read_file('42','4')
    second = service.read_file('42','4', offset=first['next_offset'])
    assert first['text'] + second['text'] == buf.decode() and second['next_offset'] is None
    assert canvas.get.call_args.args[0] == '/api/v1/courses/42/files/4'
    canvas.get.return_value[0]['locked_for_user'] = True
    with pytest.raises(SyncError):
        service.read_file('42','4')


def test_only_current_course_images_are_read(school):
    service, canvas = school
    canvas.rows["discussion_topics"][0]["message"] = (
        '<img src="https://outside.invalid/files/5"><img src="/courses/77/files/2">'
        '<img src="/courses/42/files/4/preview"><img src="/files/4">')
    with patch('elearning_mcp.reading.read_file', return_value={'text':'考试安排','status':'completed','next_offset':None}) as read:
        result = service.fetch(resource_types=['announcement'], cursors={})
        assert '考试安排' in result['source_items'][0]['payload']['body']
        assert read.call_count == 1 and read.call_args.args[1:3] == ('42','4')
        assert not service.fetch(resource_types=['announcement'], cursors=result['cursors'])['source_items']
        assert read.call_count == 1


def test_office_text_order(tmp_path):
    from zipfile import ZipFile
    from elearning_mcp.reading import extract_text
    path = tmp_path/'test.pptx'
    with ZipFile(path, 'w') as z:
        z.writestr('ppt/presentation.xml', '<p xmlns:r="urn:r"><sldId r:id="two"/><sldId r:id="one"/></p>')
        z.writestr('ppt/_rels/presentation.xml.rels','<Relationships><Relationship Id="one" Target="slides/slide1.xml"/><Relationship Id="two" Target="slides/slide2.xml"/></Relationships>')
        for i in [1,2]:
            z.writestr(f'ppt/slides/slide{i}.xml', f'<s><p><t>内容{i}</t></p></s>')
    text = extract_text(path,'.pptx',lambda:None)
    assert text.index('内容2') < text.index('内容1') and '幻灯片 2' in text


def test_one_bad_total_does_not_hide_visible_grades():
    from elearning_mcp.gradebook import parse_page
    data = {"graded":None, "rows":[dict(id="submission_4",title="项目",graded=True,score="0",cell="0"),
                                  dict(id="submission_final-grade",title="汇总",points="",score="不可读")]}
    book = parse_page(data, include_totals=False)
    assert book["items"]["4"]["score"] == 0 and book["items"]["4"]["points_possible"] is None


def test_undated_and_unknown_are_not_missing(school):
    service, canvas = school
    canvas.rows['assignments'] = [
        dict(id=4,name='小测',submission={'workflow_state':'submitted','missing':False}),
        dict(id=5,name='作业',submission={'workflow_state':'unsubmitted','missing':True}),
        dict(id=6,name='批阅中',submission={'workflow_state':'pending_review','score':55}),
        dict(id=7,name='作业补充',submission={'workflow_state':'graded','score':0,'excused':True})]
    canvas.rows['quizzes'] = [dict(id=44,assignment_id=4,title='小测')]
    data = service.fetch(view='grades')
    by_id = {x['payload']['item_id']:x['payload'] for x in data['source_items']}
    assert by_id['4']['item_type'] == 'quiz' and by_id['4']['submission_label'] == '已提交'
    assert by_id['5']['submission_label'] == '缺失'
    assert by_id['6']['grading_status'] == '待复核' and by_id['6']['score'] is None
    assert by_id['7']['grading_status'] == '免交' and by_id['7']['score'] is None
    assert service.fetch(view='todo')['total'] == 1


def test_partial_read_does_not_lose_grade(school):
    service, canvas = school
    def run(cursor):
        return service.fetch(cursors=cursor,resource_types=['grade','announcement'])
    base = run({})['cursors']
    canvas.rows['assignments'][0]['submission']['score'] = 33
    canvas.rows['discussion_topics'] = SyncError('课程不可访问')
    assert run(base)['cursors'] == {}
    canvas.rows['discussion_topics'] = []
    result = run(base)
    assert result['source_items'][0]['payload']['previous_grade']['score'] == 0
    assert not run(result['cursors'])['source_items']


def test_no_misattribution_across_courses(school):
    service, canvas = school
    canvas.rows['discussion_topics'][0]['message'] = '<a href="/courses/43/assignments/2">作业</a>'
    result = service.fetch(resource_types=['assignment','announcement'])
    assert not any(x['payload'].get('related_entities') for x in result['source_items'])


def test_unreadable_summary_does_not_stop_individual_reminders():
    page = Mock(url=BASE+'/courses/42/grades')
    page.evaluate.return_value = dict(graded=True, rows=[
        dict(id='submission_2', title='作业', graded=True, cell='75 / 100', score='75'),
        dict(id='submission_final-grade', title='合计', score='不可核实', points='')])
    result = read_page(page, BASE, 42, lambda:None)
    assert result['total'] is None and result['items']['2']['score'] == 75


def test_two_courses_with_same_title_and_id(school):
    service, canvas = school
    canvas.rows['courses'].append({'id': 43, 'name': '另一门课'})
    canvas.rows['quizzes'] = []
    canvas.rows['assignments'][0]['submission'] = {'workflow_state':'unsubmitted'}
    original = canvas.list

    def by_course(path, params=None):
        rows = original(path, params)
        if path.endswith('/43/assignments'):
            return [dict(rows[0], due_at='2026-09-09T13:00:00Z')]
        return rows

    canvas.list = by_course
    both = service.fetch(view='todo', course_ids=['42','43'])
    assert [x['source_id'] for x in both['source_items']] == ['43:assignment:2','42:assignment:2']
    assert service.fetch(view='todo',course_ids=['43'])['total'] == 1
    assert service.fetch(view='grades',course_ids=['42','43'],query='作业')['total'] == 2


def test_grade_read_error_is_not_empty_success(school):
    service, _ = school

    def fail(_course):
        raise SyncError('成绩页未能加载')

    with patch('elearning_mcp.source.grade_reader',return_value=nullcontext(fail)):
        result = service.fetch(view='grades')
        assert result['status'] == 'partial'
        assert result['source_items'] == [] and result['errors']


def test_office_empty_and_text_only_pages(tmp_path):
    from elearning_mcp.reading import extract_text
    from zipfile import ZipFile
    path = tmp_path/'materials.docx'
    with ZipFile(path,'w') as z:
        z.writestr('word/document.xml','<doc><p><r><t>开头</t></r></p><p><r><t>末段</t></r></p></doc>')
    assert extract_text(path,'.docx',lambda:None) == '开头\n末段'


def test_inaccessible_notice_image_is_not_an_ocr_failure(school):
    service, canvas = school
    canvas.rows['discussion_topics'][0]['message'] = '<img src="/courses/42/files/4/preview">'
    canvas.get = Mock(return_value=({'id': 4, 'hidden_for_user': True}, None))
    with patch('elearning_mcp.reading._ocr') as ocr:
        result = service.fetch(resource_types=['announcement'], cursors={})
    body = result['source_items'][0]['payload']['body']
    assert '学校端图片不可访问' in body and '识别失败' not in body and '自动识别' not in body
    ocr.assert_not_called()


def test_file_display_name_preserves_web_title_and_original_name(school):
    service, canvas = school
    canvas.rows['files'] = [
        dict(id=1, filename='%E8%AF%BE.pptx', display_name='第2组.pptx'),
        dict(id=2, filename='lecture.pdf'),
    ]
    first, second = service.list_files()['files']
    assert first['filename'] == '%E8%AF%BE.pptx'
    assert first['display_name'] == '第2组.pptx'
    assert second['display_name'] == second['filename']
