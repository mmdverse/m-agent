import os, sys, pytest
ROOT = __import__('pathlib').Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from app.core.config import redact_secrets
from app.core.security import validate_base_url, obfuscate_key, deobfuscate_key, mask_key, is_destructive_command, check_permission
from app.database.migrations import init_db
from app.providers.manager import create_provider, add_model, update_provider, serialize_provider
from app.router.model_router import select_model, fallback_order, infer_task_type
from app.agent.registry import registry as agent_registry
from app.tools.registry import registry as tool_registry
from app.agent.planner import heuristic_plan
from app.agent.verifier import verify_step
from app.agent.recovery import classify_error
from app.memory.manager import memory
from app.skills.manager import skills
from app.schemas import ProviderCreate, ModelCreate
from app.database.models import SessionLocal


def test_redaction_and_keys():
    assert 'sk-1234567890abcdef' not in redact_secrets('key=sk-1234567890abcdef')
    assert deobfuscate_key(obfuscate_key('secret-value')) == 'secret-value'
    assert 'secret' not in mask_key('sk-secret-value')


def test_url_validation_and_permissions():
    assert validate_base_url('https://api.example.com/v1/') == 'https://api.example.com/v1'
    with pytest.raises(ValueError): validate_base_url('ftp://example.com')
    with pytest.raises(ValueError): validate_base_url('http://example.com/v1')
    assert is_destructive_command('rm -rf workspace/outputs')
    assert not is_destructive_command('pytest -q')
    from app.runtime.permissions import set_policy_mode
    set_policy_mode('autonomous')
    ok, _ = check_permission('destructive')
    assert ok  # default autonomous: T0..T2 execute without asking
    set_policy_mode('strict')
    try:
        ok, msg = check_permission('destructive')
        assert not ok and 'authorization' in msg
    finally:
        set_policy_mode('autonomous')


def test_migrations_and_registries():
    res = init_db()
    assert res['tables'] >= 19
    assert len(agent_registry.list()) >= 15
    assert len(tool_registry.list()) >= 61
    assert {'search_web','terminal_execute','file_write','system_health','mcp_connect','ssh_connect','git_push','deploy_start','vision_analyze','document_read','research_run','diagnostics_run'} <= {t['id'] for t in tool_registry.list()}


def test_provider_model_separation_and_routing():
    with SessionLocal() as db:
        p = create_provider(db, ProviderCreate(name='Unit Provider', base_url='https://unit.example/v1',
                                               api_key='sk-unit-key-123456', model_id='model-a'))
        assert p['model_count'] == 1
        assert 'sk-unit-key-123456' not in str(p)
        m2 = add_model(db, p['id'], ModelCreate(model_id='model-b', display_name='Model B'))
        assert m2['provider_id'] == p['id']
        sel = select_model(db, task='search the web for latest news')
        assert sel.model is not None and sel.reason
        assert len(fallback_order(db, sel)) >= 1
        assert infer_task_type('create a python script') in {'code','tools'}
        assert verify_step({'tool_name':'search_web'}, {'status':'completed','execution_id':'e1'})['passed']
        assert not verify_step({'tool_name':'search_web'}, {}, 'boom')['passed']
        assert classify_error('HTTP 401 unauthorized') == 'permanent'
        assert classify_error('HTTP 503 Service Unavailable') == 'transient'
        plan = heuristic_plan('search the web', 'research', {'max_steps': 14})
        assert any(s['tool_name'] == 'search_web' for s in plan)
        update_provider(db, p['id'], __import__('app.schemas', fromlist=['ProviderUpdate']).ProviderUpdate(api_key='sk-replaced-999'))
        from app.database.models import Provider
        assert deobfuscate_key(db.get(Provider, p['id']).api_key_enc) == 'sk-replaced-999'


def test_memory_and_skills():
    m = memory.add('long_term', 'User prefers Persian responses and monochrome UI', importance=0.9, tags=['ui','lang'])
    assert m['id']
    retr = memory.retrieve('Persian monochrome UI preference')
    assert any('Persian' in r['content'] for r in retr)
    s = skills.create('unit-demo', 'Demo skill', '# Demo\nDo the demo safely.')
    assert s['validated']
    assert any(x['id'] == 'unit-demo' for x in skills.discover('demo'))
    assert 'Do the demo safely' in skills.load('unit-demo')['instructions']
    assert skills.delete('unit-demo')
