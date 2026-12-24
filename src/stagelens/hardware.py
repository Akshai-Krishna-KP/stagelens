"""Explainable model-fit estimates, not a throughput benchmark."""

import platform
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from contextlib import nullcontext

import psutil

from .catalog import CatalogClient, CatalogError
from .model_names import is_cloud_tag, normalize_name, split_model
from .ollama import CloudModelError, ModelError, OllamaClient

GIB = 1024 ** 3


@dataclass
class Device:
    total_ram: int
    available_ram: int
    cpu_cores: int
    gpu_free: int = 0
    gpu_total: int = 0
    gpu_name: str = "No supported GPU detected"
    unified_memory: bool = False
    gpu_count: int = 0


def detect_device() -> Device:
    memory = psutil.virtual_memory()
    total, available = memory.total, memory.available
    # Respect a common Linux container limit rather than reporting the host's RAM.
    for root, maximum, current in (
        (Path("/sys/fs/cgroup"), "memory.max", "memory.current"),
        (Path("/sys/fs/cgroup/memory"), "memory.limit_in_bytes", "memory.usage_in_bytes"),
    ):
        try:
            cap = int((root / maximum).read_text().strip())
            used = int((root / current).read_text().strip())
            if cap < total:
                total, available = cap, min(available, max(0, cap - used))
        except (OSError, ValueError):
            pass
    device = Device(total, available, psutil.cpu_count(logical=False) or 1)
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        device.unified_memory = True
        device.gpu_name = "Apple Silicon (shared system memory)"
        return device
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if result.returncode == 0:
            cards = []
            for row in result.stdout.splitlines():
                name, total_mb, free_mb = row.rsplit(",", 2)
                cards.append((int(free_mb) * 1024 ** 2, int(total_mb) * 1024 ** 2, name.strip()))
            if cards:
                device.gpu_free, device.gpu_total, device.gpu_name = max(cards)
                device.gpu_count = len(cards)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return device


def model_details(name: str, timeout: float, *, api: OllamaClient | None = None) -> dict:
    """Use actual installed sizes where possible; never download or load a model."""
    if is_cloud_tag(split_model(name)[1]):
        raise CloudModelError("Cloud-backed models are unsupported; choose a local model tag.")
    result = {"weights": None, "source": "unknown",
              "installed": False, "info": {}, "ram_resident": 0, "vram_resident": 0,
              "notes": []}
    metadata_timeout = min(timeout, 5)
    target = normalize_name(name)
    try:
        with nullcontext(api) if api is not None else OllamaClient(metadata_timeout) as connection:
            for item in connection.models(timeout=metadata_timeout):
                if normalize_name(item.get("model") or item["name"]) == target:
                    result.update(weights=item.get("size", 0), source="installed model size", installed=True)
                    break
            if result["installed"]:
                result["info"] = connection.show(name, timeout=metadata_timeout).get("model_info", {})
                for running in connection.models(running=True, timeout=metadata_timeout):
                    if normalize_name(running.get("model") or running["name"]) == target:
                        vram = running.get("size_vram", 0)
                        result["ram_resident"] = max(0, running.get("size", 0) - vram)
                        result["vram_resident"] = vram
                        break
    except CloudModelError:
        raise
    except (ModelError, ValueError) as exc:
        # A report is useful offline; expose uncertainty instead of pretending success.
        result["notes"].append(f"Ollama metadata unavailable: {exc}")
    if not result["weights"]:
        try:
            result["weights"] = CatalogClient(timeout=metadata_timeout).model_size(name)
            result["source"] = "live Ollama manifest"
        except CatalogError as exc:
            result["notes"].append(str(exc))
    return result


def estimate_memory(weights: int, context: int, info: dict) -> tuple[int, str]:
    """Weights + runtime overhead + an FP16 KV-cache approximation."""
    family = info.get("general.architecture", "")
    layers = info.get(f"{family}.block_count")
    heads = info.get(f"{family}.attention.head_count")
    kv_heads = info.get(f"{family}.attention.head_count_kv")
    embedding = info.get(f"{family}.embedding_length")
    kv_bytes = int(GIB * context / 4096)
    method = "fallback: 1 GiB KV memory per 4096 tokens"
    if all(isinstance(x, int) and x > 0 for x in (layers, heads, kv_heads, embedding)):
        key = info.get(f"{family}.attention.key_length", embedding // heads)
        value = info.get(f"{family}.attention.value_length", embedding // heads)
        if isinstance(key, int) and isinstance(value, int) and key > 0 and value > 0:
            kv_bytes = context * layers * kv_heads * (key + value) * 2
            method = "FP16 KV estimate from model metadata (hybrid architectures may differ)"
    return int(weights * 1.15 + 0.5 * GIB + kv_bytes), method


def assess_device(device: Device, details: dict, context: int) -> dict:
    notes = list(details.get("notes", []))
    notes.append("Estimate only: speed also depends on memory bandwidth, CPU/GPU support, "
                 "model architecture and other workloads. No inference benchmark was run.")
    weights = details["weights"]
    report = {"device": asdict(device), "context": context, "source": details["source"],
              "installed": details["installed"], "estimated_required_bytes": None,
              "rating": "unknown", "notes": notes}
    if not weights:
        notes.append("Unknown model size. Pull the model with Ollama, then run this check again.")
        return report
    required, method = estimate_memory(weights, context, details.get("info", {}))
    report["estimated_required_bytes"] = required
    notes.append(method)
    ram = min(device.total_ram, device.available_ram + details.get("ram_resident", 0))
    # /api/ps aggregates residency across GPUs, so reclaim it only on a single card.
    reclaim = details.get("vram_resident", 0) if device.gpu_count == 1 else 0
    vram = min(device.gpu_total, device.gpu_free + reclaim)
    # Apple GPU memory is shared; never add it to system RAM.
    if device.unified_memory:
        ram = min(device.total_ram, ram + details.get("vram_resident", 0))
        accelerated = ram >= required * 1.25
        fits = ram >= required
    else:
        accelerated = vram >= required * 1.25 and ram >= 0.5 * GIB
        # Avoid assuming arbitrary multi-GPU pooling or split-offload support.
        fits = ram >= required or (vram >= required and ram >= 0.5 * GIB)
    if accelerated:
        report["rating"] = "can run smoothly"
        notes.append("Estimated accelerated-memory fit with at least 25% headroom; "
                     "actual Ollama accelerator support must still be verified.")
    elif fits:
        report["rating"] = "can run, but not optimal"
        notes.append("CPU fallback or limited accelerator headroom; reviews may be slow.")
    else:
        report["rating"] = "cannot run this model"
        notes.append("Insufficient currently available memory under this conservative estimate. "
                     "Try a smaller model/context or free memory. Split offload and swap are not assumed.")
    return report


def check_model(name: str, context: int = 8192, timeout: float = 5,
                *, api: OllamaClient | None = None) -> dict:
    return {"model": name, **assess_device(detect_device(), model_details(name, timeout, api=api), context)}
