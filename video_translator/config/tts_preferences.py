from __future__ import annotations

from .installation import installation_settings
from ..common.models import StepId
from .step_defaults import default_value


DEFAULT_PROVIDER_SETTING = "tts/defaultProvider"
VIENEU_DEVICE_MODES = ("Project", "Auto", "CPU", "GPU")
VIENEU_GPU_DTYPES = ("float32", "float16", "bfloat16")


def vieneu_runtime_preferences() -> tuple[str, str, int]:
    settings = installation_settings()
    device = settings.value("tts/vieneu/device", "Project", type=str)
    dtype = settings.value("tts/vieneu/dtype", "float32", type=str)
    batch_size = settings.value("tts/vieneu/batchSize", 1, type=int)
    return (
        device if device in VIENEU_DEVICE_MODES else "Project",
        dtype if dtype in VIENEU_GPU_DTYPES else "float32",
        min(max(batch_size, 1), 32),
    )


def set_vieneu_runtime_preferences(device: str, dtype: str, batch_size: int) -> None:
    settings = installation_settings()
    settings.setValue("tts/vieneu/device", device)
    settings.setValue("tts/vieneu/dtype", dtype)
    settings.setValue("tts/vieneu/batchSize", batch_size)
    settings.sync()


def default_tts_provider() -> str:
    return str(
        installation_settings().value(
            DEFAULT_PROVIDER_SETTING,
            default_value(StepId.TTS, "provider"),
        )
    ).strip() or str(default_value(StepId.TTS, "provider"))


def set_default_tts_provider(provider: str) -> None:
    settings = installation_settings()
    settings.setValue(DEFAULT_PROVIDER_SETTING, provider)
    settings.sync()
