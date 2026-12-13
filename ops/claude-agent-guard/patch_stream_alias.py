"""Serialize one SSE reasoning field for clients using a serde alias.

Run with the production vLLM Python. Does not import or restart the engine.
"""
import datetime
import importlib.util
from pathlib import Path
import shutil


def patched_source(source):
    before, marker, rest = source.partition('class DeltaMessage(OpenAIBaseModel):')
    if not marker:
        raise ValueError('DeltaMessage not found')
    body, end, after = rest.partition('\n\nclass GenerationError(')
    if not end:
        raise ValueError('Unexpected DeltaMessage boundary')
    if '# Emit only one reasoning alias in SSE.' in body:
        return source
    old = '''        elif data.get("reasoning") is not None and "reasoning_content" not in data:
            data["reasoning_content"] = data["reasoning"]
        return data'''
    new = '''        elif data.get("reasoning") is not None and "reasoning_content" not in data:
            data["reasoning_content"] = data["reasoning"]
        # Emit only one reasoning alias in SSE. Clients may deserialize
        # reasoning_content as an alias of reasoning and reject both together.
        data.pop("reasoning", None)
        return data'''
    if body.count(old) != 1:
        raise ValueError('Unexpected serializer; refusing an ambiguous edit')
    body = body.replace(old, new)
    result = before + marker + body + end + after
    compile(result, '<patched protocol>', 'exec')
    return result


def main():
    root = Path(importlib.util.find_spec('vllm').origin).parent
    path = root / 'entrypoints/openai/engine/protocol.py'
    source = path.read_text(encoding='utf-8')
    new = patched_source(source)
    if new == source:
        print('already patched')
        return
    backup = path.with_name('protocol.py.bak-single-reasoning-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
    shutil.copy2(path, backup)
    tmp = path.with_name('protocol.py.single-reasoning-tmp')
    tmp.write_text(new, encoding='utf-8')
    tmp.replace(path)
    print('backup:', backup)


if __name__ == '__main__':
    main()
