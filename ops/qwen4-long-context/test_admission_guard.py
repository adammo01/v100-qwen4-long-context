"""Exercise admission accounting without loading a GPU or model."""
import asyncio
import json
import unittest
from unittest.mock import patch
from admission_guard import AdmissionGuard


class GuardTest(unittest.IsolatedAsyncioTestCase):
    async def test_vision_serialization_and_limits(self):
        entered, release = asyncio.Event(), asyncio.Event()
        captured = []
        async def app(scope, receive, send):
            data = json.loads((await receive())["body"])
            captured.append((scope["path"], data))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            if scope["path"] == "/tokenize":
                await send({"type": "http.response.body", "body": b'{"count":1024}'})
            else:
                entered.set()
                await release.wait()
                await send({"type": "http.response.body", "body": b"ok"})
        guard = AdmissionGuard(app)
        async def invoke(n):
            events = []
            async def receive():
                return {"type": "http.request", "body": json.dumps({"messages": [{"role": "user", "content": [
                    {"type": "image_url", "image_url": {"url": "test"}} for _ in range(n)]}], "max_tokens": 32,
                    "mm_processor_kwargs": {"max_pixels": 999999999}}).encode()}
            async def send(e):
                events.append(e)
            await guard({"type": "http", "method": "POST", "path": "/v1/chat/completions", "headers": []}, receive, send)
            return events
        with patch("admission_guard.normalize_image", return_value=("normalized",1024)):
            first = asyncio.create_task(invoke(32))
            await entered.wait()
            self.assertEqual(guard.vision_active, 1)
            entered.clear()
            second = asyncio.create_task(invoke(1))
            await entered.wait()
            self.assertEqual(guard.vision_active, 2)
            self.assertEqual((await invoke(1))[0]["status"], 429)
            self.assertEqual((await invoke(33))[0]["status"], 400)
            self.assertEqual(captured[0][1]["mm_processor_kwargs"]["size"]["longest_edge"], 4194304)
            self.assertFalse(captured[0][1]["mm_processor_kwargs"]["do_resize"])
            self.assertEqual(guard.reserved, 282624)
            release.set()
            await asyncio.gather(first, second)
        self.assertEqual((guard.active, guard.vision_active, guard.reserved), (0, 0, 0))
        with patch("admission_guard.normalize_image", side_effect=ValueError("invalid image")):
            self.assertEqual((await invoke(1))[0]["status"], 400)
        with patch("admission_guard.normalize_image", return_value=("normalized",4194304)):
            self.assertEqual((await invoke(10))[0]["status"], 400)
        self.assertEqual((guard.active, guard.vision_active, guard.reserved), (0, 0, 0))
        self.assertEqual(guard.vision_pixels, 0)

    async def test_larger_history_and_aggregate_pixel_budget(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def app(scope, receive, send):
            await receive()
            await send({"type":"http.response.start", "status":200, "headers":[]})
            if scope['path'] == '/tokenize':
                await send({"type":"http.response.body", "body":b'{"count":1024}'})
            else:
                entered.set()
                await release.wait()
                await send({"type":"http.response.body", "body":b'ok'})
        guard = AdmissionGuard(app)
        async def invoke(n):
            events=[]
            body=json.dumps({'messages':[{'role':'user','content':[
                {'type':'image_url','image_url':{'url':'test'}} for _ in range(n)]}], 'max_tokens':32}).encode()
            async def receive(): return {'type':'http.request','body':body}
            async def send(event): events.append(event)
            await guard({'type':'http','method':'POST','path':'/v1/chat/completions','headers':[]},receive,send)
            return events
        with patch('admission_guard.normalize_image',return_value=('native',4194304)):
            first=asyncio.create_task(invoke(9))  # 36 Mi now fits one request
            await entered.wait()
            self.assertEqual(guard.vision_pixels,37748736)
            refused=await invoke(8)  # 36 + 32 > former aggregate 64 Mi
            self.assertEqual(refused[0]['status'],429)
            self.assertIn(b'vision_pixel_capacity_exceeded',refused[1]['body'])
            self.assertEqual(guard.vision_pixels,37748736)  # partial reservation released
            entered.clear()
            second=asyncio.create_task(invoke(7))  # exact aggregate 64 Mi fits
            await entered.wait()
            self.assertEqual(guard.vision_pixels,67108864)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError): await first
            self.assertEqual(guard.vision_pixels,29360128)
            release.set()
            await second
        self.assertEqual((guard.vision_pixels,guard.vision_active,guard.active,guard.reserved),(0,0,0,0))

    async def test_pixels_are_preserved(self):
        import base64
        import io
        from PIL import Image
        from admission_guard import normalize_image
        image = Image.new('RGB',(187,73))
        image.putdata([(i % 256,(i*37)%256,(i*91)%256) for i in range(187*73)])
        stream = io.BytesIO(); image.save(stream,format='PNG')
        url, pixels = normalize_image('data:image/png;base64,' + base64.b64encode(stream.getvalue()).decode())
        prepared = Image.open(io.BytesIO(base64.b64decode(url.split(',',1)[1])))
        self.assertEqual(prepared.size,(192,96))
        self.assertEqual(prepared.crop((0,0,187,73)).tobytes(),image.tobytes())
        self.assertEqual(pixels,192*96)

    async def test_budget_and_disconnect_release(self):
        entered = asyncio.Event()
        release = asyncio.Event()
        calls = []
        async def app(scope, receive, send):
            data = json.loads((await receive())["body"])
            await send({"type": "http.response.start", "status": 200, "headers": []})
            if scope["path"] == "/tokenize":
                await send({"type": "http.response.body", "body": b'{"count":260000}'})
            else:
                calls.append(data)
                entered.set()
                await release.wait()
                await send({"type": "http.response.body", "body": b"ok"})
        guard = AdmissionGuard(app)
        async def invoke(output=4096):
            events = []
            async def receive():
                return {"type": "http.request", "body": json.dumps({"messages": [{"role": "user", "content": "hi"}], "max_tokens": output}).encode()}
            async def send(event):
                events.append(event)
            await guard({"type": "http", "method": "POST", "path": "/v1/chat/completions", "headers": []}, receive, send)
            return events
        first = asyncio.create_task(invoke())
        await entered.wait()
        entered.clear()
        second = asyncio.create_task(invoke())
        await entered.wait()
        rejected = await invoke()
        self.assertEqual(rejected[0]["status"], 429)
        self.assertEqual(len(calls), 2)
        too_long = await invoke(300000)
        self.assertEqual(too_long[0]["status"], 400)
        self.assertEqual(guard.active, 2)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.assertEqual(guard.active, 1)
        release.set()
        await second
        self.assertEqual((guard.active, guard.reserved), (0, 0))
        accepted = await invoke()
        self.assertEqual(accepted[0]["status"], 200)

    async def test_slots_and_tokenizer_failure(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 401, "headers": []})
            await send({"type": "http.response.body", "body": b"denied"})
        guard = AdmissionGuard(app)
        async def run():
            events = []
            async def receive():
                return {"type": "http.request", "body": b'{"messages":[{"role":"user","content":"hi"}]}'}
            async def send(event):
                events.append(event)
            await guard({"type": "http", "method": "POST", "path": "/v1/chat/completions", "headers": []}, receive, send)
            return events
        guard.active = 4
        self.assertEqual((await run())[0]["status"], 429)
        guard.active = 0
        self.assertEqual((await run())[0]["status"], 401)
        self.assertEqual((guard.active, guard.reserved), (0, 0))


if __name__ == "__main__":
    unittest.main()
