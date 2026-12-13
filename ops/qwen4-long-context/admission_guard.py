"""Single API-process, conservative text/image admission for this V100 profile.

Use with --middleware admission_guard.AdmissionGuard (one API process only).
Reservations deliberately do not discount shared prefixes or cached tokens.
"""
import json
import os
import asyncio
import base64
import io
import urllib.request

IMAGE_PROCESSOR = {"do_resize": False, "size": {"longest_edge": 4194304, "shortest_edge": 1024}}
MAX_IMAGES = 32
MAX_IMAGE_PIXELS = 4194304
MAX_REQUEST_PIXELS = 37748736  # 36 Mi pixels, including conversation history
MAX_CONCURRENT_PIXELS = 67108864  # keep the former 2 * 32 Mi aggregate ceiling


def normalize_image(url):
    """Keep native pixels; pad to the 32px patch grid, never downsample."""
    from PIL import Image, ImageOps
    if not isinstance(url, str):
        raise ValueError("image_url.url must be a string.")
    if url.startswith("data:image/"):
        header, encoded = url.split(",", 1)
        if not header.endswith(";base64"):
            raise ValueError("Use a base64 image data URL or an HTTP(S) image URL.")
        raw = base64.b64decode(encoded, validate=True)
    elif url.startswith(("https://", "http://")):
        with urllib.request.urlopen(url, timeout=15) as response:
            raw = response.read(16 * 1024 * 1024 + 1)
    else:
        raise ValueError("Use a base64 image data URL or an HTTP(S) image URL.")
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("Each encoded image must be <= 16 MiB; no automatic quality reduction is applied.")
    with Image.open(io.BytesIO(raw)) as source:
        if source.width * source.height > MAX_IMAGE_PIXELS:
            raise ValueError(f"Image {source.width}x{source.height} exceeds {MAX_IMAGE_PIXELS} pixels per image. Crop the relevant region; the server will not shrink it.")
        image = ImageOps.exif_transpose(source).convert("RGB")
    width, height = ((v + 31) // 32 * 32 for v in image.size)
    if width * height > MAX_IMAGE_PIXELS or max(width, height) > 4096:
        raise ValueError(f"Patch-aligned image {width}x{height} exceeds the native-resolution budget; crop it instead of downsampling.")
    if image.size != (width, height):
        canvas = Image.new("RGB", (width, height), "white")
        canvas.paste(image, (0, 0))
        image = canvas
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode(), width * height


class AdmissionGuard:
    def __init__(self, app):
        self.app = app
        self.limit = int(os.getenv("QWEN_ADMISSION_TOKENS", "589824"))
        self.context = 524288
        self.slots = 4
        self.active = 0
        self.reserved = 0
        self.vision_active = 0
        self.vision_pixels = 0

    async def error(self, send, status, code, message):
        headers = [(b"content-type", b"application/json")]
        if status == 429:
            headers.append((b"retry-after", b"5"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": json.dumps({"error": {
            "message": message, "type": "admission_error", "code": code,
            "param": None}}).encode()})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path not in ("/v1/chat/completions", "/v1/completions"):
            if path.startswith(("/v1/responses", "/v1/messages", "/inference", "/invocations")):
                return await self.error(send, 400, "unsupported_guarded_endpoint",
                                        "Use /v1/chat/completions for guarded generation.")
            return await self.app(scope, receive, send)
        # This ASGI object lives in one event loop. Updates contain no await.
        if self.active >= self.slots:
            return await self.error(send, 429, "concurrency_limit", "Four requests are already admitted; retry later.")
        self.active += 1
        reservation = 0
        vision = False
        vision_pixels = 0
        try:
            raw = bytearray()
            while True:
                event = await receive()
                if event["type"] == "http.disconnect":
                    return
                raw.extend(event.get("body", b""))
                if len(raw) > 64 * 1024 * 1024:
                    return await self.error(send, 413, "body_too_large", "Request body exceeds 64 MiB.")
                if not event.get("more_body", False):
                    break
            try:
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object.")
                if data.get("n", 1) != 1 or data.get("best_of", 1) not in (None, 1) or data.get("use_beam_search", False):
                    raise ValueError("Guarded profile requires n=1 and no beam search/best_of expansion.")
                output = data.get("max_completion_tokens")
                if output is None:
                    output = data.get("max_tokens")
                if output is None:
                    output = 4096
                    data["max_tokens"] = output
                if type(output) is not int or output < 1:
                    raise ValueError("Output token budget must be a positive integer.")
                if output >= self.context:
                    return await self.error(send, 400, "context_length_exceeded", "Input plus requested output must be <= 524288 tokens.")
                if path.endswith("/chat/completions"):
                    messages = data.get("messages")
                    if not isinstance(messages, list) or not messages:
                        raise ValueError("messages must be a nonempty list.")
                    images = []
                    for msg in messages:
                        content = msg.get("content")
                        if isinstance(content, list):
                            for part in content:
                                if part.get("type") == "image_url":
                                    images.append(part)
                                elif part.get("type") != "text":
                                    raise ValueError("Only text and image_url content are enabled.")
                    if len(images) > MAX_IMAGES:
                        raise ValueError(f"Received {len(images)} images including history; maximum {MAX_IMAGES}. Start a new conversation or remove old images.")
                    if images:
                        if self.vision_active >= 2:
                            return await self.error(send, 429, "vision_busy", "Two image requests are already admitted; retry later.")
                        self.vision_active += 1
                        vision = True
                        try:
                            pixels = 0
                            for part in images:
                                image_url, count_pixels = await asyncio.to_thread(normalize_image, part["image_url"]["url"])
                                pixels += count_pixels
                                if pixels > MAX_REQUEST_PIXELS:
                                    raise ValueError(f"Images including history require {pixels} padded pixels; budget is {MAX_REQUEST_PIXELS}. Remove old images or start a new conversation; no images were downsampled.")
                                if self.vision_pixels + count_pixels > MAX_CONCURRENT_PIXELS:
                                    return await self.error(send, 429, "vision_pixel_capacity_exceeded",
                                        f"Busy: image requests reserve {self.vision_pixels} padded pixels; aggregate budget is {MAX_CONCURRENT_PIXELS}. Retry after another image request finishes; no images were downsampled.")
                                # No await between checking and reserving. Other requests
                                # see pixels already held during asynchronous normalization.
                                self.vision_pixels += count_pixels
                                vision_pixels += count_pixels
                                part["image_url"] = {"url": image_url}
                        except Exception as exc:
                            raise ValueError(f"Unable to read image: {exc}") from exc
                        # Same normalized pixels and processor bounds for counting
                        # and actual generation; clients cannot raise this cap.
                        data["mm_processor_kwargs"] = IMAGE_PROCESSOR
                    fields = ("model", "messages", "tools", "chat_template", "chat_template_kwargs",
                              "add_generation_prompt", "continue_final_message", "add_special_tokens", "mm_processor_kwargs")
                else:
                    if not isinstance(data.get("prompt"), str):
                        raise ValueError("Guarded completions requires a single text prompt.")
                    if data.get("suffix"):
                        raise ValueError("suffix is unsupported by the guarded profile.")
                    fields = ("model", "prompt", "add_special_tokens")
                token_body = json.dumps({k: data[k] for k in fields if k in data}).encode()
            except (ValueError, TypeError, AttributeError) as exc:
                return await self.error(send, 400, "invalid_guarded_request", str(exc))

            # Call the installed server's own tokenizer and chat template, through
            # the inner ASGI app with the original authentication headers.
            token_scope = dict(scope, path="/tokenize", raw_path=b"/tokenize", query_string=b"")
            token_scope["headers"] = [(k, v) for k, v in scope["headers"]
                                      if k.lower() not in (b"content-length", b"content-type")]
            token_scope["headers"] += [(b"content-type", b"application/json"),
                                        (b"content-length", str(len(token_body)).encode())]
            sent_token_body = False
            async def token_receive():
                nonlocal sent_token_body
                if not sent_token_body:
                    sent_token_body = True
                    return {"type": "http.request", "body": token_body, "more_body": False}
                return await receive()
            token_events = []
            async def token_send(event):
                token_events.append(event)
            await self.app(token_scope, token_receive, token_send)
            status = next((e["status"] for e in token_events if e["type"] == "http.response.start"), 503)
            if status != 200:
                for event in token_events:
                    await send(event)
                return
            try:
                count = json.loads(b"".join(e.get("body", b"") for e in token_events))["count"]
                if type(count) is not int or count < 1:
                    raise ValueError("Invalid tokenizer count")
            except (KeyError, ValueError, TypeError):
                return await self.error(send, 503, "tokenizer_unavailable", "Could not verify token budget; request was not submitted.")
            if count + output > self.context:
                return await self.error(send, 400, "context_length_exceeded",
                                        f"Input {count} + output {output} exceeds 524288 tokens.")
            # Round and allow per-request overhead; do not spend the full 755766
            # measured KV capacity. Cached/shared prefixes are not discounted.
            required = ((count + output + 1023) // 1024) * 1024 + 8192
            if vision:
                required += 131072
            if self.reserved + required > self.limit:
                return await self.error(send, 429, "token_capacity_exceeded",
                    f"Busy: reserved {self.reserved}, request needs {required}, admission budget {self.limit}. Retry after another request finishes.")
            reservation = required
            self.reserved += reservation
            body = json.dumps(data).encode()
            scope = dict(scope)
            scope["headers"] = [(k, v) for k, v in scope["headers"] if k.lower() != b"content-length"]
            scope["headers"].append((b"content-length", str(len(body)).encode()))
            delivered = False
            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()
            await self.app(scope, replay, send)
        finally:
            self.reserved -= reservation
            self.active -= 1
            if vision:
                self.vision_active -= 1
            self.vision_pixels -= vision_pixels
