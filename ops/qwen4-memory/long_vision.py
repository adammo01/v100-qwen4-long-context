"""Measure actual long-text + native-2K image retrieval on an isolated endpoint."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import threading


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default='http://127.0.0.1:8085')
    parser.add_argument('--target', type=int, default=780000)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    sys.path.insert(0, '/home/ubuntu/qwen4-longctx-qualification-20261205')
    import qualify as q
    spec = importlib.util.spec_from_file_location('native_vision', root / 'check_native_vision.py')
    v = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v)
    image, codes = v.picture(2)
    q.BASE = args.base
    q.MODEL = q.request('/v1/models')['data'][0]['id']
    q.OUT = Path(args.out)
    original = q.payload
    def payload(text):
        body = original(text)
        body['messages'][-1]['content'] = [
            {'type': 'image_url', 'image_url': {'url': image}},
            {'type': 'text', 'text': text}]
        return body
    q.payload = payload
    text, _, expected = q.document(args.target, 2026120613)
    text += '\nAlso read ALPHA from the attached screenshot; include it as SCREEN_ALPHA in the same JSON.\n'
    expected['SCREEN_ALPHA'] = codes['ALPHA']
    size = q.count(text)
    stop, samples = threading.Event(), []
    observer = threading.Thread(target=q.observe, args=(stop, samples), daemon=True)
    observer.start()
    try:
        result = q.send(text, expected, f'native-2k-with-{args.target}-context')
        result['tokenizer_count'] = size
        q.persist(result)
    finally:
        stop.set()
        observer.join(timeout=10)
        q.persist({'event': 'telemetry', 'samples': samples})
    if not result['passed']:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
