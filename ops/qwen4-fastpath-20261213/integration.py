"""Run the actual patched chat method and ASGI guard up to sampling, without a GPU."""

import asyncio
import json
from types import SimpleNamespace as NS
from unittest.mock import patch
from starlette.requests import Request
from starlette.responses import JSONResponse
from candidate import serving as chat
from candidate.admission_guard import AdmissionGuard
from vllm.entrypoints.openai.chat_completion import serving as installed


class SamplePoint(Exception):
    pass


async def test():
    class Stub:
        renderer = NS(tokenizer=NS(get_vocab=lambda: {}, encode=lambda *a, **kw: [13]))
        models = NS(model_name=lambda *a: "test")
        model_config = NS(max_model_len=524288)
        override_max_tokens = None
        chat_template = None
        reasoning_parser_cls = None
        _prefix_cache_boundaries = NS(_generation_prompt=lambda *a: ())
        _assistant_reasoning_cache = NS(
            splice_prompt_tokens=lambda msgs, ids, *a, **kw: ids + [3] * 100
        )
        _effective_chat_template_kwargs = _effective_sampling_params = lambda *a: {}

        def _base_request_id(*a):
            return "stub"

        _maybe_get_adapters = _get_data_parallel_rank = lambda *a, **kw: None

        def _extract_prompt_components(self, inp):
            return NS(token_ids=inp["prompt_token_ids"])

        def _extract_prompt_len(self, inp):
            return len(inp["prompt_token_ids"])

        create_error_response = staticmethod(
            chat.OpenAIServingChat.create_error_response
        )

        async def render_chat_request(self, request):
            return [], [{"prompt_token_ids": [1] * 100}]

    async def app(scope, receive, send):
        request = Request(scope, receive)
        data = await request.json()
        assert scope["path"] == "/v1/chat/completions"
        obj = chat.ChatCompletionRequest.model_validate(data)
        try:
            result = await chat.OpenAIServingChat._create_chat_completion(
                Stub(), obj, request
            )
        except SamplePoint:
            assert g.reserved > 0
            response = JSONResponse({"ok": True})
        else:
            assert isinstance(result, chat.ErrorResponse) and g.reserved == 0
            response = JSONResponse(result.model_dump(), status_code=result.error.code)
        await response(scope, receive, send)

    with patch.object(installed, "OpenAIServingChat", chat.OpenAIServingChat):
        g = AdmissionGuard(app)
    assert g.final_count
    for out, limit, status in [
        (524088, 589824, 200),
        (524089, 589824, 400),
        (850, 9216, 429),
    ]:
        g.limit = limit
        events = []

        async def recv():
            body = {
                "model": "test",
                "messages": [{"role": "user", "content": "hello"}],
                "max_tokens": out,
            }
            return {"type": "http.request", "body": json.dumps(body).encode()}

        async def send(event):
            events.append(event)

        with patch.object(chat, "get_max_tokens", side_effect=SamplePoint):
            await g(
                {
                    "type": "http",
                    "path": "/v1/chat/completions",
                    "method": "POST",
                    "headers": [],
                },
                recv,
                send,
            )
        assert len(events) == 2 and events[0]["status"] == status, events
        if status != 200:
            assert json.loads(events[1]["body"])["error"]["type"] == "admission_error"
        assert not g.reserved and not g.active
        print("post-splice", out, limit, status, "PASS")


asyncio.run(test())
