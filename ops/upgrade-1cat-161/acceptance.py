"""Functional checks for thinking, tools, original 2K images and refusals."""
import base64
import io
import json
import urllib.error
import urllib.request
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

BASE = 'http://127.0.0.1:8084'
STATE = Path('/home/ubuntu/upgrade-1cat-20261210')
results = {}


def call(body):
    req = urllib.request.Request(BASE + '/v1/chat/completions',
        data=json.dumps({'model': 'Qwen4-35B-A3B-NVFP4', 'temperature': 0,
                         'max_tokens': 2048, **body}).encode(),
        headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=300) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def record(name, result, predicate):
    results[name] = result
    (STATE / 'acceptance.json').write_text(json.dumps(results, ensure_ascii=False, indent=2))
    assert predicate(result), (name, result)
    print(name, 'PASS', flush=True)


thinking = {'chat_template_kwargs': {'enable_thinking': True, 'reasoning_effort': 'high'}}
record('thinking_and_answer', call({**thinking, 'messages': [{'role': 'user',
    'content': 'Compute 17 * 23. Give the final answer as JSON with key product.'}]}),
    lambda r: r[0] == 200 and bool(r[1]['choices'][0]['message'].get('reasoning_content')
        or r[1]['choices'][0]['message'].get('reasoning'))
        and '391' in (r[1]['choices'][0]['message'].get('content') or ''))

tool = {'type': 'function', 'function': {'name': 'lookup_ticket',
    'description': 'Look up the status of a ticket by ID.', 'parameters': {
        'type': 'object', 'properties': {'ticket_id': {'type': 'string'}},
        'required': ['ticket_id']}}}
record('automatic_tool_call', call({**thinking, 'tools': [tool], 'tool_choice': 'auto',
    'messages': [{'role': 'user', 'content': 'Use lookup_ticket to check ticket INC-7391. Do not invent its status.'}]}),
    lambda r: r[0] == 200 and any(t['function']['name'] == 'lookup_ticket'
        and json.loads(t['function']['arguments']).get('ticket_id') == 'INC-7391'
        for t in r[1]['choices'][0]['message'].get('tool_calls', [])))

font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf', 24)
image = Image.new('RGB', (2560, 1440), 'white')
draw = ImageDraw.Draw(image)
for position, text in [((60, 60), 'ALPHA: AERO-7391'), ((1100, 700), 'BETA: NOVA-4826'),
                       ((1900, 1320), 'GAMMA: LUMA-1658')]:
    draw.text(position, text, font=font, fill='black')
buf = io.BytesIO()
image.save(buf, format='PNG')
part = {'type': 'image_url', 'image_url': {'url':
        'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()}}
vision = {'chat_template_kwargs': {'enable_thinking': False}, 'messages': [{'role': 'user',
    'content': [part, {'type': 'text', 'text': 'Read ALPHA, BETA and GAMMA exactly. Return JSON.'}]}]}
record('original_2k_ocr', call(vision), lambda r: r[0] == 200 and all(x in
    (r[1]['choices'][0]['message'].get('content') or '')
    for x in ('AERO-7391', 'NOVA-4826', 'LUMA-1658')))
history = {**vision, 'messages': [{'role': 'user', 'content': [part] * 8 + [
    {'type': 'text', 'text': 'Eight screenshots. Read ALPHA from the last screenshot.'}]}]}
record('eight_original_2k', call(history), lambda r: r[0] == 200 and 'AERO-7391'
    in (r[1]['choices'][0]['message'].get('content') or ''))
record('pixel_budget_rejection', call({**vision, 'messages': [{'role': 'user',
    'content': [part] * 11 + [{'type': 'text', 'text': 'Read these.'}]}]}), lambda r: r[0] == 400)
record('context_rejection', call({'max_tokens': 524288, 'messages': [{'role': 'user',
    'content': 'Hello'}]}), lambda r: r[0] == 400)
assert urllib.request.urlopen(BASE + '/health', timeout=10).status == 200
