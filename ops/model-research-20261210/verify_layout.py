"""Compare checkpoint metadata without loading tensors or executing model code."""
import hashlib
import json
from pathlib import Path
import struct

HERE = Path(__file__).resolve().parent
MODEL = Path("D:/AI-Models/Qwen4-35B-A3B-Unbound-NVFP4-d1d4a69a")
base = json.loads((HERE / "base-schema.json").read_text(encoding="utf-8-sig"))
manifest = json.loads((MODEL / "DOWNLOAD-VERIFICATION.json").read_text())
if manifest["status"] != "complete_verified":
    raise RuntimeError("Download and full-file verification must finish first")
index = json.loads((MODEL / "model.safetensors.index.json").read_text())
schemas = {}
for name in sorted(set(index["weight_map"].values())):
    with (MODEL / name).open("rb") as stream:
        size = struct.unpack("<Q", stream.read(8))[0]
        if size > 128 * 1024**2:
            raise RuntimeError(f"Unexpected header length: {name}")
        header = json.loads(stream.read(size))
    for key, value in header.items():
        if key == "__metadata__":
            continue
        if key in schemas or index["weight_map"].get(key) != name:
            raise RuntimeError(f"Duplicate tensor or index mismatch: {key}")
        schemas[key] = {"dtype": value["dtype"], "shape": value["shape"]}
if schemas.keys() != index["weight_map"].keys():
    raise RuntimeError("Tensor headers do not cover the weight index")
digest = hashlib.sha256(json.dumps(schemas, sort_keys=True,
                                   separators=(",", ":")).encode()).hexdigest()
config = json.loads((MODEL / "config.json").read_text())
report = json.loads((HERE / "layout-comparison.json").read_text())
report.update(candidate_tensor_schema_sha256=digest,
              tensor_names_dtypes_shapes_identical=digest == base["schema_sha256"],
              candidate_tokenizer_sha256=hashlib.sha256(
                  (MODEL / "tokenization_qwen4.py").read_bytes()).hexdigest(),
              production_tokenizer_sha256=base["tokenizer_sha256"],
              quantization_config_identical=config.get("quantization_config") == base["quantization_config"],
              text_config_identical=config.get("text_config") == base["text_config"],
              download_status=manifest["status"],
              verdict="static_metadata_checked_runtime_not_tested")
(HERE / "layout-comparison.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
(HERE / "download-verification.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(json.dumps(report, indent=2))
if not report["tensor_names_dtypes_shapes_identical"]:
    raise RuntimeError("Candidate tensor metadata differs from production")
