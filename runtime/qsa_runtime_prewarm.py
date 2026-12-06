"""Reserve paged-QSA CUDA launch resources before vLLM sizes its KV pool.

Called after the worker's initial MemorySnapshot, so persistent non-PyTorch
runtime resources are included in the subsequent non-KV memory profile.
The scoring kernel and attention selection are unchanged.
"""
import math
import torch
from vllm.logger import init_logger

logger = init_logger(__name__)


def prewarm_qwen4_qsa(model_config, cache_config):
    text = model_config.hf_text_config
    if (not str(getattr(text, "model_type", "")).startswith("qwen4")
            or torch.cuda.get_device_capability()[0] != 7
            or torch.cuda.get_device_capability()[1] != 0
            or model_config.max_model_len < 262144):
        return
    from vllm.models.qwen4_exp.nvidia.ops.qsa import qsa_mqa_paged

    ratio = int(getattr(text, "indexer_compress_ratio", 4))
    block_size = int(cache_config.block_size or 2048)
    if ratio != 4 or block_size % ratio:
        raise RuntimeError("QSA resource prewarm requires qualified ratio=4 page layout")
    page_size = block_size // ratio
    page_width = math.ceil(model_config.max_model_len / block_size)
    before, _ = torch.cuda.mem_get_info()
    # No random calls: preserve the worker's sampling RNG state.
    q = torch.full((80, 4, 128), .1, device="cuda", dtype=torch.float16)
    keys = torch.full((1, page_size, 1, 128), .1, device="cuda", dtype=torch.float16)
    pages = torch.zeros((2, page_width), device="cuda", dtype=torch.int32)
    mapping = torch.cat((torch.zeros(4, device="cuda", dtype=torch.int32),
                         torch.ones(76, device="cuda", dtype=torch.int32)))
    positions = torch.cat((torch.arange(259996, 260000, device="cuda", dtype=torch.int32),
                           torch.arange(76, device="cuda", dtype=torch.int32)))
    lengths = torch.tensor([260000, 76], device="cuda", dtype=torch.int32)
    logits, visible = qsa_mqa_paged(q, keys, pages, mapping, positions, lengths, ratio,
                                   num_columns=65536, shared_key_scoring=False)
    expected = torch.relu(q[0].float() @ keys[0, :128, 0].float().t()).sum(0) / math.sqrt(128)
    error = (logits[0, :128] - expected).abs().max().item()
    if error > .002 or int(visible[0].item()) != 64999:
        raise RuntimeError(f"QSA resource prewarm numerical check failed: {error}")
    torch.cuda.synchronize()
    del q, keys, pages, mapping, positions, lengths, logits, visible, expected
    torch.cuda.empty_cache()
    after, _ = torch.cuda.mem_get_info()
    logger.info("Qwen4 paged-QSA runtime resources prewarmed before KV sizing: "
                "driver delta %.1f MiB, max_abs_error=%g", (before - after) / 2**20, error)
