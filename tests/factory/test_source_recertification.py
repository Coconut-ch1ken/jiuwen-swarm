from hashlib import sha256
from types import SimpleNamespace

import pytest

from jiuwenswarm.factory.actor_source_tools import register


HEAD = 'a' * 40
TREE = 'b' * 40
DIGEST = sha256(b'abcdef').hexdigest()


def test_bound_recheck_returns_only_new_exact_native_receipts():
    calls = []

    def call(release, capability, value):
        assert release == 'bound-current-release'
        calls.append((capability, value))
        if capability == 'inspect':
            result = dict(head=HEAD, tree=TREE, root='/bound-checkout', status='')
        else:
            assert value['path'] == 'src/engine.cpp'
            result = dict(path=value['path'], sha256=DIGEST, bytes=6, text='bcd', next_offset=4)
        return dict(call=f'native-{len(calls)}', complete=True, state='succeeded', completeness='complete',
                    outputs=dict(result=result))

    tools = {}
    server = SimpleNamespace(tool=lambda: lambda fn: tools.setdefault(fn.__name__, fn))
    host = SimpleNamespace(call=call, describe=lambda release: {'capabilities': {'inspect': {}, 'read': {}}})
    catalog = SimpleNamespace(dispatch_digest='active-dispatch', host=host,
                              release_for=lambda name: 'bound-current-release')
    register(server, catalog)
    recheck = tools['cc_source_recheck_ranges']
    row = {'path': 'src/engine.cpp', 'offset': 1, 'end_offset': 4, 'sha256': DIGEST}
    with pytest.raises(ValueError, match='bounded'):
        recheck(HEAD, [dict(row, end_offset=100000)])
    assert not calls
    result = recheck(HEAD, [row])
    assert result['dispatch'] == 'active-dispatch'
    assert result['checkout'] == {'root': '/bound-checkout', 'head': HEAD, 'tree': TREE}
    assert result['ranges'] == [dict(row, bounded_read_call_ids=['native-2'])]
    assert [name for name, _ in calls] == ['inspect', 'read', 'inspect']
    with pytest.raises(ValueError, match='clean checkout'):
        recheck('c' * 40, [row])
    assert [name for name, _ in calls] == ['inspect', 'read', 'inspect', 'inspect']


def test_signoff_examples_use_the_bound_selectors_and_evidence_names():
    from jiuwenswarm.factory.parallel_run import evidence_check_templates

    outputs = [dict(name='map', kind='evidence'), dict(name='patch', kind='diff')]
    checks = [dict(cc='one', outputs=['map'], checker={'tools': []}),
              dict(cc='two', outputs=['map'], checker={'tools': []}),
              dict(cc='other', outputs=['patch'], checker={'tools': []}),
              dict(cc='source', outputs=['map'], checker={'tools': [dict(tool='source.verify', outputs=['map'])]})]
    examples = evidence_check_templates(dict(node_id='inspect', check=dict(outputs=outputs, ccs=checks)))
    assert [x['output'] for x in examples] == ['cc:one', 'cc:two']
    for example in examples:
        assert set(example) == {'node_id', 'output', 'candidates', 'step_claim'}
        assert example['candidates'] == {'map': {'refs': {'evidence_ids': ['<observation ID>']}}}


def test_actor_omits_refs_only_examples_for_muse_checker_inputs(store):
    import json

    from jiuwenswarm.factory import node_contract, scheduler
    from jiuwenswarm.factory.parallel_run import node_message
    from test_node_check_integration import contract, isolated_node

    document = contract()
    pin = node_contract.node(node_contract.from_contract(document), 'pin_inputs')
    isolated_node(store, document, pin, finalize=True)
    item, = scheduler.next_work(store, 'task')['runnable']
    assert {name for check in item['capsule_checks'] for name in check['outputs']} == {'checkpoint_pin', 'source_pin'}
    # These checkers also need the cited index path and source commit respectively.
    controller = SimpleNamespace(store=store, _remaining=lambda task, state: {})
    message = json.loads(node_message(controller, store.get_task('task'), {}, item, None, True))
    assert 'evidence_signoff_examples' not in message
    assert 'candidates[output_name].verifier_inputs' in message['closure']
