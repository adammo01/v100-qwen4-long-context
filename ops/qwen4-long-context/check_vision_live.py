"""Visual correctness and admission regression against the deployed server."""
import base64
import io
import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from PIL import Image, ImageDraw

BASE = "http://127.0.0.1:8084"


def image_url(color, shape, size=512):
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    box = (size // 4, size // 4, size * 3 // 4, size * 3 // 4)
    if shape == "circle":
        draw.ellipse(box, fill=color)
    elif shape == "square":
        draw.rectangle(box, fill=color)
    else:
        draw.polygon([(size // 2, size // 4), (size // 4, size * 3 // 4),
                      (size * 3 // 4, size * 3 // 4)], fill=color)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode()


def request(parts, stream=False, minimum=None):
    payload = {"model": "Qwen4-35B-A3B-NVFP4", "messages": [{"role": "user", "content": parts}],
               "max_tokens": 1024 if stream else 256, "stream": stream, "temperature": 0,
               "chat_template_kwargs": {"enable_thinking": False}}
    if minimum:
        payload["min_tokens"] = minimum
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    started = time.monotonic()
    try:
        response = urllib.request.urlopen(req, timeout=180)
        if stream:
            return response
        result = {"status": response.status, "elapsed": time.monotonic() - started, "body": json.load(response)}
        response.close()
        return result
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, "body": json.load(exc)}


def parts(images, prompt):
    return [{"type": "image_url", "image_url": {"url": url}} for url in images] + [{"type": "text", "text": prompt}]


red = image_url("red", "circle", 2048)  # Exercises server-side downscaling too.
blue = image_url("blue", "square")
green = image_url("green", "triangle")
yellow = image_url("yellow", "circle")
results = {}
results["single"] = request(parts([red], "Describe the color and shape in this image, in English."))
assert results["single"]["status"] == 200, results
answer = results["single"]["body"]["choices"][0]["message"]["content"].lower()
assert "red" in answer and "circle" in answer, answer
results["four_images"] = request(parts([red, blue, green, yellow],
    "Describe each of the four images in order. State the color and shape of each, in English."))
assert results["four_images"]["status"] == 200, results["four_images"]
answer = results["four_images"]["body"]["choices"][0]["message"]["content"].lower()
assert all(word in answer for word in ("red", "blue", "green", "yellow", "circle", "square", "triangle")), answer
assert answer.index("red") < answer.index("blue") < answer.index("green") < answer.index("yellow"), answer
results["five_images"] = request(parts([blue] * 5, "Describe these."))
assert results["five_images"]["status"] == 400
held = request(parts([blue], "List hundreds of details and possible uses of this image."), True, 1024)
assert not isinstance(held, dict), held
try:
    held.readline()
    results["second_vision"] = request(parts([green], "Describe this image."))
    assert results["second_vision"]["status"] == 429
    results["text_during_vision"] = request("What is 17 times 23? Give only the number.")
    assert results["text_during_vision"]["status"] == 200
    assert "391" in results["text_during_vision"]["body"]["choices"][0]["message"]["content"]
finally:
    held.close()
time.sleep(2)
results["after_cancel"] = request(parts([green], "State the shape and color, in English."))
assert results["after_cancel"]["status"] == 200
with urllib.request.urlopen(BASE + "/health", timeout=10) as response:
    results["health"] = response.status
Path("vision-live-results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
print(json.dumps({k: v["status"] if isinstance(v, dict) else v for k, v in results.items()}))
