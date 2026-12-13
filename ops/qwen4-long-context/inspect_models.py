"""Pin and inspect public checkpoint metadata without downloading weights."""
import argparse
import concurrent.futures
import json
import urllib.request
from pathlib import Path


def read(url):
    with urllib.request.urlopen(url, timeout=40) as response:
        return json.load(response)


def inspect(model):
    meta = read("https://huggingface.co/api/models/" + model)
    revision = meta["sha"]
    base = f"https://huggingface.co/{model}/resolve/{revision}/"
    config = read(base + "config.json")
    index = read(base + "model.safetensors.index.json")
    quant = config.get("quantization_config", {})
    result = {"model": model, "revision": revision,
        "license": meta.get("cardData", {}).get("license"),
        "model_type": config.get("model_type"),
        "architectures": config.get("architectures"),
        "context": config.get("text_config", {}).get("max_position_embeddings"),
        "quant_method": quant.get("quant_method"),
        "quant_algo": quant.get("quant_algo"),
        "quant_algorithms": sorted({v.get("quant_algo", "") for v in quant.get("quantized_layers", {}).values()}),
        "bytes": index.get("metadata", {}).get("total_size"),
        "tensor_count": len(index["weight_map"]),
        "mtp_tensor_count": sum(k.startswith("mtp.") for k in index["weight_map"]),
        "ple_tensor_count": sum("ngram" in k or ".ple." in k for k in index["weight_map"]),
        "status": "metadata only; V100 loading and quality not tested"}
    target = OUT / model.replace("/", "--")
    target.mkdir(parents=True, exist_ok=True)
    for name, value in [("config", config), ("index", index), ("summary", result)]:
        (target / (name + ".json")).write_text(json.dumps(value, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    OUT = Path(args.out)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(inspect, model): model for model in args.models}
        for future in concurrent.futures.as_completed(futures):
            try:
                print(json.dumps(future.result(), ensure_ascii=False), flush=True)
            except Exception as exc:
                print(json.dumps({"model": futures[future], "error": str(exc)}), flush=True)
