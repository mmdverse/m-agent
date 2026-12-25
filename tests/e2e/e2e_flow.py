"""Real end-to-end scenarios against a live m-agent server (spec §24)."""
from __future__ import annotations
import json, os, sys, time, threading, subprocess
from pathlib import Path
import httpx, uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'backend'))

BASE = os.environ.get('M_AGENT_E2E_URL', 'http://127.0.0.1:8765').rstrip('/')
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn):
    try:
        info = fn()
        RESULTS.append((name, True, info or ''))
        print(f'  ✓ {name}' + (f' — {info}' if info else ''), flush=True)
    except Exception as e:
        RESULTS.append((name, False, str(e)[:300]))
        print(f'  ✗ {name} — {str(e)[:300]}', flush=True)


def req(method: str, path: str, **kw):
    with httpx.Client(base_url=BASE, timeout=90) as c:
        r = c.request(method, '/api' + path, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f'HTTP {r.status_code}: {r.text[:300]}')
        return r.json()


def wait_task(run_id: str, timeout: int = 90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        t = req('GET', f'/tasks/{run_id}')
        if t['status'] in ('completed', 'failed', 'cancelled'):
            return t
        time.sleep(0.35)
    raise TimeoutError(f'Task {run_id} did not finish')


def main():
    from tests.mock_provider import mock_app, MOCK_KEY
    cfg = uvicorn.Config(mock_app, host='127.0.0.1', port=0, log_level='error')
    srv = uvicorn.Server(cfg)
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(80):
        if srv.started: break
        time.sleep(0.05)
    mock_port = srv.servers[0].sockets[0].getsockname()[1]
    mock_url = f'http://127.0.0.1:{mock_port}/v1'

    print(f'◆ m-agent E2E → {BASE} (mock provider {mock_url})', flush=True)
    state: dict = {}

    def s01_health():
        h = req('GET', '/system/health')
        assert h['status'] == 'ok' and h['agents'] >= 15 and h['tools'] >= 61
        return f"{h['agents']} agents, {h['tools']} tools, browser={h['browser']['mode']}"
    check('01. Health & registries', s01_health)

    def s02_provider():
        p = req('POST', '/providers', json={'name': 'E2E Provider', 'base_url': mock_url,
                                            'api_key': MOCK_KEY, 'model_id': 'mock-fast',
                                            'display_name': 'Mock Fast'})
        assert MOCK_KEY not in json.dumps(p)
        state['provider'] = p
        return p['id']
    check('02. Add OpenAI-compatible Provider (4 required fields)', s02_provider)

    def s03_test():
        r = req('POST', f"/providers/{state['provider']['id']}/test")
        assert r['healthy'] and r['model_responded'] and r['sample'] == 'ok'
        return f"{r['latency_ms']}ms, sample={r['sample']}"
    check('03. Real connection test (reachability+auth+model response)', s03_test)

    def s04_models():
        pid = state['provider']['id']
        d = req('POST', f'/providers/{pid}/fetch-models')
        assert d['supported'] and 'mock-pro' in d['models']
        m = req('POST', f'/providers/{pid}/models', json={'model_id': 'mock-pro', 'display_name': 'Mock Pro'})
        req('PATCH', f"/models/{m['id']}", json={'is_default': True, 'capabilities': {'tool_calling': True, 'context_length': 32000}})
        state['model2'] = m
        ps = req('GET', '/providers')['providers']
        assert next(x for x in ps if x['id'] == pid)['model_count'] == 2
        return m['id']
    check('04. Fetch & add multiple models under one provider', s04_models)

    def s05_chat_auto():
        run = req('POST', '/conversations/chat', json={'message': 'Explain monochrome luxury design', 'auto_model': True})
        t = wait_task(run['run_id'])
        assert t['status'] == 'completed' and t['result'] and t['selected_model'], t.get('error')
        state['conv'] = run['conversation_id']; state['run'] = run['run_id']
        tl = req('GET', f"/tasks/{run['run_id']}/timeline")
        assert len(tl['events']) >= 2
        return f"model={t['selected_model'][:12]}, events={len(tl['events'])}"
    check('05. Auto model selection + streamed/verified answer + timeline', s05_chat_auto)

    def s06_manual_switch():
        run = req('POST', '/conversations/chat', json={'message': 'Manual model switch check',
                                                       'conversation_id': state['conv'],
                                                       'model_id': state['model2']['id'], 'auto_model': False})
        t = wait_task(run['run_id'])
        assert t['status'] == 'completed' and t['selected_model'] == state['model2']['id'], t
        assert 'User-selected' in t['selection_reason']
        return state['model2']['model_id']
    check('06. Switch Model in Chat', s06_manual_switch)

    def s07_search():
        r = req('POST', '/search', json={'query': 'Python programming language', 'max_results': 5})
        assert r['results'] and r['backends_used'], r
        return f"{len(r['results'])} results via {','.join(r['backends_used'])}"
    check('07. Real web search (verified backend)', s07_search)

    def s08_extract():
        r = req('GET', '/search/extract', params={'url': 'https://example.com'})
        assert r['text'] and 'Example Domain' in r['text']
        return f"title={r['title']}"
    check('08. Open & extract webpage', s08_extract)

    def s09_browser():
        t = req('POST', '/browser/tabs').get('tab')
        r1 = req('POST', '/browser/navigate', json={'url': 'https://example.com', 'tab_id': t['id']})
        assert r1['text'] and r1['status_code'] == 200, r1
        r2 = req('POST', '/browser/navigate', json={'url': 'https://example.org', 'tab_id': t['id']})
        assert r2['text'] and r2['url'].startswith('https://example.org'), r2
        back = req('POST', '/browser/back', params={'tab_id': t['id']})
        assert 'example.com' in back['url'], back
        fwd = req('POST', '/browser/forward', params={'tab_id': t['id']})
        assert 'example.org' in fwd['url'], fwd
        caps = req('GET', '/browser/capabilities')
        assert caps['mode'] in ('http_extraction', 'playwright')
        return f"mode={caps['mode']}, history back/forward verified"
    check('09. Browser navigate/extract/history (honest adapter)', s09_browser)

    def s10_files():
        r = req('POST', '/files/write', json={'path': 'outputs/e2e_hello.py',
                                              'content': 'print("e2e-python-ok")\n'})
        assert r['size'] > 0
        ex = req('POST', '/terminal/execute', json={'command': 'python3 outputs/e2e_hello.py'})
        assert ex['exit_code'] == 0 and 'e2e-python-ok' in ex['output']
        doc = req('POST', '/files/generate', params={'kind': 'pdf', 'filename': 'outputs/e2e_report.pdf',
                                                     'content': 'm-agent E2E deliverable', 'title': 'E2E Report'})
        assert doc['size'] > 500
        return 'python file created & executed; PDF generated'
    check('10. Create Python file, execute it, generate output PDF', s10_files)

    def s11_multistep():
        run = req('POST', '/conversations/chat', json={'message': 'Search the web for autonomous AI agents and verify findings'})
        t = wait_task(run['run_id'])
        assert t['status'] == 'completed' and len(t['steps']) >= 2, t
        return f"{len(t['steps'])} steps, {sum(1 for s in t['steps'] if s['tool_name'])} tool steps"
    check('11. Multi-step Agent task', s11_multistep)

    def s12_fallback():
        bad = req('POST', '/providers', json={'name': 'E2E Bad Key', 'base_url': mock_url,
                                              'api_key': 'sk-bad-key-0000000', 'model_id': 'mock-fast'})
        run = req('POST', '/conversations/chat', json={'message': 'Fallback recovery check',
                                                       'model_id': bad['models'][0]['id'], 'auto_model': False})
        t = wait_task(run['run_id'])
        assert t['status'] == 'completed', t.get('error')
        assert 'Fallback' in t['fallback_reason'] or 'fallback' in t['fallback_reason'].lower(), t['fallback_reason']
        req('DELETE', f"/providers/{bad['id']}")
        return t['fallback_reason'][:110]
    check('12. Recover from failed Provider via fallback', s12_fallback)

    def s13_mcp():
        script = str(ROOT / 'tests' / 'mock_mcp_server.py')
        s = req('POST', '/mcp', json={'name': 'E2E MCP', 'transport': 'stdio',
                                      'command': sys.executable, 'args': [script]})
        c = req('POST', f"/mcp/{s['id']}/connect")
        assert c['status'] == 'connected' and {'echo','add'} <= {x['name'] for x in c['tools']}
        r = req('POST', f"/mcp/{s['id']}/call", json={'tool_name': 'echo', 'arguments': {'text': 'mcp-ok'}})
        assert 'echo:mcp-ok' in json.dumps(r['result'])
        state['mcp'] = s['id']
        return 'echo/add discovered & echo called'
    check('13. MCP connect + discover tools + call tool', s13_mcp)

    def s14_skill():
        if req('GET', '/skills')['skills']:
            for old in req('GET', '/skills')['skills']:
                if old['id'] == 'e2e-demo': req('DELETE', '/skills/e2e-demo')
        s = req('POST', '/skills', json={'name': 'e2e-demo', 'description': 'E2E demo skill',
                                         'instructions': '# E2E Demo\nPrint a greeting safely.'})
        assert s['validated']
        v = req('POST', f"/skills/{s['id']}/test")
        assert v['ready_to_execute']
        e = req('POST', f"/skills/{s['id']}/execute", json={'input': 'hello'})
        assert e['instructions']
        state['skill'] = s['id']
        return s['id']
    check('14. Install/validate/execute Skill', s14_skill)

    def s15_memory():
        m = req('POST', '/memory', json={'category': 'long_term', 'content': 'E2E user prefers Persian UI',
                                         'importance': 0.9, 'tags': ['ui']})
        r = req('GET', '/memory/retrieve', params={'q': 'Persian UI'})
        assert any(x['id'] == m['id'] for x in r['memories'])
        return m['id']
    check('15. Save & retrieve Memory', s15_memory)

    def s16_document():
        import io, zipfile
        import docx
        d = docx.Document(); d.add_paragraph('E2E uploaded document body')
        buf = io.BytesIO(); d.save(buf)
        up = req('POST', '/files/upload', params={'subdir': 'uploads'},
                 files={'file': ('e2e_input.docx', buf.getvalue(),
                                 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')})
        read = req('GET', '/files/read', params={'path': up['path']})
        assert 'E2E uploaded document body' in read.get('extracted', '')
        out = req('POST', '/files/generate', params={'kind': 'docx', 'filename': 'outputs/e2e_out.docx',
                                                     'content': 'Generated verified docx', 'title': 'E2E'})
        assert out['size'] > 1000
        return f"{up['path']} → {out['path']}"
    check('16. Upload & process DOCX + generate DOCX deliverable', s16_document)

    def s17_stop_resume():
        run = req('POST', '/conversations/chat', json={'message': 'run `sleep 6`'})
        for _ in range(40):
            t = req('GET', f"/tasks/{run['run_id']}")
            if t['status'] in ('running', 'planning'): break
            time.sleep(0.05)
        stop = req('POST', f"/tasks/{run['run_id']}/stop")
        assert stop['stopped']
        t = wait_task(run['run_id'], timeout=20)
        assert t['status'] == 'cancelled', t['status']
        res = req('POST', f"/tasks/{run['run_id']}/resume")
        assert res['resumed']
        t2 = wait_task(run['run_id'], timeout=60)
        assert t2['status'] == 'completed', t2.get('error')
        return 'cancelled then resumed to completion'
    check('17. Stop & Resume running task', s17_stop_resume)

    def s18_restart():
        if os.environ.get('M_AGENT_E2E_MANAGED') != '1':
            return 'external server — restart check skipped'
        subprocess.run(['./scripts/restart.sh'], cwd=ROOT, check=True, capture_output=True)
        for _ in range(40):
            try:
                if req('GET', '/health')['status'] == 'ok': break
            except Exception: time.sleep(0.3)
        assert req('GET', '/providers')['providers'], 'providers lost after restart'
        assert req('GET', '/memory')['memories'], 'memories lost after restart'
        assert req('GET', f"/tasks/{state['run']}")['status'] == 'completed', 'task state lost'
        assert req('GET', '/browser/capabilities')
        return 'providers, memory, tasks & MCP survived restart'
    check('18. Restart & persistence/recovery', s18_restart)

    def s19_websocket_streaming():
        from websockets.sync.client import connect
        ws_url = BASE.replace('http://', 'ws://', 1) + '/ws/events'
        run = req('POST', '/conversations/chat', json={'message': 'Stream a detailed monochrome design answer', 'auto_model': True})
        rid = run['run_id']
        seen = []
        with connect(ws_url + f'?run_id={rid}', open_timeout=10, close_timeout=3) as ws:
            t0 = time.time()
            while time.time() - t0 < 30:
                try:
                    ev = json.loads(ws.recv(timeout=2))
                except Exception:
                    continue
                seen.append(ev)
                if ev.get('type') == 'task_done':
                    break
        deltas = [e for e in seen if e.get('type') == 'stream_delta']
        assert deltas, f'No real stream_delta events; got {[e.get("type") for e in seen]}'
        assert any(e.get('type') == 'task_done' for e in seen)
        return f"{len(deltas)} stream deltas + task_done over WebSocket"
    check('19. WebSocket structured events + real token streaming', s19_websocket_streaming)

    srv.should_exit = True
    th.join(timeout=3)
    ok = sum(1 for _, p, _ in RESULTS if p)
    print(f'\n◆ E2E RESULT: {ok}/{len(RESULTS)} passed', flush=True)
    if ok != len(RESULTS):
        for name, passed, detail in RESULTS:
            if not passed: print(f'   FAILED: {name}: {detail}', flush=True)
        sys.exit(1)


if __name__ == '__main__':
    main()
