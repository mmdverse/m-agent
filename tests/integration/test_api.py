import os, sys, time, json, asyncio
ROOT = __import__('pathlib').Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
import pytest


def wait_task(client, run_id, timeout=45):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(f'/api/tasks/{run_id}')
        if r.status_code == 200 and r.json()['status'] in ('completed','failed','cancelled'):
            return r.json()
        time.sleep(0.25)
    raise TimeoutError('task did not finish')


def test_provider_connection_test_and_multiple_models(client, mock_provider):
    r = client.post('/api/providers', json={
        'name': 'Integration Mock', 'base_url': mock_provider['url'],
        'api_key': mock_provider['key'], 'model_id': 'mock-fast',
        'display_name': 'Mock Fast'})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p['has_api_key'] and mock_provider['key'] not in str(p)
    assert len(p['models']) == 1

    # Wrong key must fail real auth test
    bad = client.post('/api/providers', json={
        'name': 'Bad Key Provider', 'base_url': mock_provider['url'],
        'api_key': 'sk-wrong-key-000000', 'model_id': 'mock-fast'})
    assert bad.status_code == 200
    bt = client.post(f"/api/providers/{bad.json()['id']}/test").json()
    assert not bt['healthy'] and bt['status_code'] if False else not bt['healthy']
    client.delete(f"/api/providers/{bad.json()['id']}")

    test = client.post(f"/api/providers/{p['id']}/test").json()
    assert test['healthy'] and test['model_responded'] and test['authenticated']
    assert test['sample'] == 'ok'

    discover = client.post(f"/api/providers/{p['id']}/fetch-models").json()
    assert discover['supported'] and 'mock-pro' in discover['models']
    m = client.post(f"/api/providers/{p['id']}/models", json={'model_id':'mock-pro', 'display_name':'Mock Pro'}).json()
    provs = {x['id']: x for x in client.get('/api/providers').json()['providers']}
    assert provs[p['id']]['model_count'] == 2  # isolate: never read providers[0]
    assert client.patch(f"/api/models/{m['id']}", json={'is_default': True}).status_code == 200
    client.patch(f"/api/models/{m['id']}", json={'capabilities': {'tool_calling': True, 'context_length': 32000}})
    assert client.post(f"/api/models/{m['id']}/test").json()['healthy']


def test_terminal_and_files_real_operations(client):
    r = client.post('/api/terminal/execute', json={'command': 'echo "m-agent-real" && python3 -c "print(2+3)"'})
    assert r.status_code == 200 and 'm-agent-real' in r.json()['output'] and '5' in r.json()['output']
    assert r.json()['exit_code'] == 0 and r.json()['execution_id']

    # Path jail
    bad = client.post('/api/terminal/execute', json={'command':'pwd', 'cwd':'../../etc'})
    assert bad.json()['status'] == 'denied'
    # T0 workspace deletion executes autonomously (no question)
    dest = client.post('/api/terminal/execute', json={'command':'rm -rf outputs/nonexistent'})
    assert dest.json()['exit_code'] == 0

    w = client.post('/api/files/write', json={'path':'outputs/test.txt', 'content':'hello m-agent'})
    assert w.status_code == 200
    assert client.get('/api/files/read?path=outputs/test.txt').json()['content'] == 'hello m-agent'
    for ext in ('docx','xlsx','pdf','zip'):
        g = client.post('/api/files/generate', params={'kind':ext, 'filename':f'outputs/gen.{ext}', 'content':'a,b\n1,2\nReport line'}, json=None)
        assert g.status_code == 200, (ext, g.text)
        assert g.json()['size'] > 100
    z = client.post('/api/files/compress', params={'source':'outputs/test.txt', 'archive_path':'outputs/test.zip'})
    assert z.status_code == 200 and z.json()['size'] > 0
    assert client.post('/api/files/extract', params={'archive_path':'outputs/test.zip', 'dest_dir':'outputs/unzipped'}).status_code == 200
    assert client.delete('/api/files?path=outputs/unzipped').status_code == 200


def test_memory_projects_skills_api(client):
    m = client.post('/api/memory', json={'category':'long_term','content':'Integration test memory about monochrome UI','importance':0.8})
    assert m.status_code == 200
    assert any(x['id'] == m.json()['id'] for x in client.get('/api/memory/retrieve?q=monochrome').json()['memories'])
    p = client.post('/api/projects', json={'name':'integration-proj','description':'test'})
    assert p.status_code == 200 and p.json()['file_count'] == 0
    s = client.post('/api/skills', json={'name':'integration-skill','description':'A test skill','instructions':'# Hello\nDo things.'})
    assert s.status_code == 200 and s.json()['validated']
    assert client.post(f"/api/skills/{s.json()['id']}/test").json()['ready_to_execute']
    assert client.delete(f"/api/skills/{s.json()['id']}").json()['deleted']


def test_autonomous_chat_with_real_tool_loop(client, mock_provider):
    run = client.post('/api/conversations/chat', json={
        'message':'CALL_TOOL:terminal_execute echo autonomous-ok', 'auto_model': True}).json()
    task = wait_task(client, run['run_id'])
    assert task['status'] == 'completed', {k: task.get(k) for k in ('status','error','plan','steps')}
    assert task['selected_model']
    assert any(s['tool_name'] == 'terminal_execute' for s in task['steps'])
    timeline = client.get(f"/api/tasks/{run['run_id']}/timeline").json()
    assert len(timeline['events']) > 0
    conv = client.get(f"/api/conversations/{run['conversation_id']}").json()
    assert len(conv['messages']) >= 2
    assert client.get(f"/api/tasks/{run['run_id']}").json()['result']


def test_mcp_stdio_real_connection_and_tool_call(client):
    server_script = str(ROOT / 'tests' / 'mock_mcp_server.py')
    srv = client.post('/api/mcp', json={'name':'Test MCP', 'transport':'stdio',
                                        'command': sys.executable, 'args':[server_script]}).json()
    conn = client.post(f"/api/mcp/{srv['id']}/connect").json()
    assert conn['status'] == 'connected', conn
    names = {t['name'] for t in conn['tools']}
    assert {'echo','add'} <= names
    res = client.post(f"/api/mcp/{srv['id']}/call", json={'tool_name':'add', 'arguments':{'a':7,'b':5}}).json()
    assert res['status'] == 'completed'
    assert '12' in json.dumps(res['result'])
    client.post(f"/api/mcp/{srv['id']}/disconnect")
    client.delete(f"/api/mcp/{srv['id']}")
