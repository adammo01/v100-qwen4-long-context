"""Probe the existing Claude/CC Switch route; never print prompts or reasoning.

Only synthetic text and a synthetic tool response are sent. No tool is executed.
"""
import json
from pathlib import Path
import urllib.request


def request(body):
    settings = json.loads((Path.home() / '.claude/settings.json').read_text(encoding='utf-8-sig'))
    env = settings['env']
    key = env.get('ANTHROPIC_AUTH_TOKEN', env.get('ANTHROPIC_API_KEY', ''))
    req = urllib.request.Request(env['ANTHROPIC_BASE_URL'].rstrip('/') + '/v1/messages',
        data=json.dumps(body).encode(), headers={'Content-Type': 'application/json',
            'x-api-key': key, 'anthropic-version': '2023-06-01'})
    with urllib.request.urlopen(req, timeout=90) as response:
        if not body.get('stream'):
            return json.load(response)
        types, thinking_chars, text_chars = [], 0, 0
        stop = None
        for line in response:
            if not line.startswith(b'data: '):
                continue
            event = json.loads(line[6:])
            if event.get('type') == 'content_block_start':
                types.append(event['content_block']['type'])
            delta = event.get('delta', {})
            thinking_chars += len(delta.get('thinking', ''))
            text_chars += len(delta.get('text', ''))
            if delta.get('stop_reason'):
                stop = delta['stop_reason']
        assert text_chars > 0 and stop == 'end_turn'
        return {'stream_block_types': types, 'thinking_chars': thinking_chars,
                'text_chars': text_chars, 'stop_reason': stop}


def run():
    base = {'model': 'claude-sonnet-5', 'max_tokens': 2048,
            'messages': [{'role': 'user', 'content': 'What is 17 times 23? Give the final answer.'}]}
    results = {}
    for kind in ('enabled', 'disabled'):
        thinking = {'type': kind}
        if kind == 'enabled':
            thinking['budget_tokens'] = 1024
        data = request({**base, 'thinking': thinking})
        blocks = data['content']
        assert any(b.get('type') == 'thinking' and b.get('thinking') for b in blocks)
        assert any(b.get('type') == 'text' and '391' in b.get('text', '') for b in blocks)
        results[kind] = {'block_types': [b['type'] for b in blocks], 'stop_reason': data['stop_reason']}
    results['stream'] = request({**base, 'stream': True})
    results['stream']['thinking_visible'] = results['stream']['thinking_chars'] > 0
    assert results['stream']['thinking_visible'], 'SSE thinking must reach the Claude client'
    tool_body = {**base, 'messages': [{'role':'user', 'content':
        'Call the test_lookup tool exactly once with key sample, then report its returned value.'}],
        'tools': [{'name':'test_lookup','description':'Synthetic read-only test lookup',
                   'input_schema':{'type':'object','properties':{'key':{'type':'string'}},'required':['key']}}]}
    first = request(tool_body)
    calls = [b for b in first['content'] if b.get('type') == 'tool_use']
    assert len(calls) == 1 and calls[0]['name'] == 'test_lookup'
    final = request({**tool_body, 'messages': tool_body['messages'] + [
        {'role':'assistant','content':first['content']},
        {'role':'user','content':[{'type':'tool_result','tool_use_id':calls[0]['id'],'content':'THINK_TOOL_OK_391'}]}]})
    assert any(b.get('type') == 'text' and 'THINK_TOOL_OK_391' in b.get('text','') for b in final['content'])
    assert any(b.get('type') == 'thinking' and b.get('thinking') for b in first['content'])
    assert final['stop_reason'] == 'end_turn'
    results['tool_roundtrip'] = {'first_blocks':[b['type'] for b in first['content']],
        'final_blocks':[b['type'] for b in final['content']], 'stop_reason':final['stop_reason']}
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
