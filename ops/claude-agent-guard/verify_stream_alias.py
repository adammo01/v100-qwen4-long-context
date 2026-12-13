"""Run with the deployed vLLM Python, without loading weights/GPU workers."""
import json
from vllm.entrypoints.openai.engine.protocol import DeltaMessage, DeltaToolCall


for fields in ({'reasoning':'probe'}, {'reasoning_content':'probe'},
               {'reasoning':'probe', 'reasoning_content':'probe'}):
    data = json.loads(DeltaMessage(**fields).model_dump_json(exclude_none=True))
    assert data == {'reasoning_content':'probe'}, data
plain = DeltaMessage(content='OK').model_dump(exclude_none=True)
assert plain == {'content':'OK'}, plain
tool = DeltaMessage(tool_calls=[DeltaToolCall(index=0, id='test', type='function',
    function={'name':'test_lookup','arguments':'{}'})]).model_dump(exclude_none=True)
assert tool['tool_calls'][0]['function']['name'] == 'test_lookup', tool
print('PASS: single reasoning alias, plain text and tool delta serialization')
