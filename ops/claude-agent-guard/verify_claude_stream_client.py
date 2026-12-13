"""Actual Claude Code streaming + one harmless printf tool roundtrip."""
import json
from pathlib import Path
import subprocess
from collections import Counter


cli = Path.home() / 'AppData/Roaming/npm/node_modules/@anthropic-ai/claude-code/cli.js'
result = subprocess.run(['node', str(cli), '-p',
    "Use Bash exactly once to run printf 'THINKING_STREAM_TOOL_OK_391\\n'. "
    'Then report the observed marker. Do not use other tools.',
    '--output-format','stream-json','--verbose','--max-turns','3',
    '--tools','Bash','--allowedTools','Bash','--no-session-persistence'],
    capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=120)
types = Counter()
final = None
for line in result.stdout.splitlines():
    try:
        row = json.loads(line)
    except ValueError:
        continue
    if row.get('type') == 'assistant':
        types.update(b.get('type') for b in row.get('message',{}).get('content',[]))
    if row.get('type') == 'result':
        final = row
summary = {'exit':result.returncode, 'block_types':dict(types),
    'success':bool(final and not final.get('is_error') and final.get('subtype')=='success'),
    'observed_marker':bool(final and 'THINKING_STREAM_TOOL_OK_391' in final.get('result',''))}
print(json.dumps(summary,indent=2))
assert result.returncode == 0 and summary['success'] and summary['observed_marker']
assert types['thinking'] > 0 and types['tool_use'] == 1 and types['text'] > 0
