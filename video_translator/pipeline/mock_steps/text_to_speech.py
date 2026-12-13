from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from ...config.tts import (
    MELO_LANGUAGE_CODES,
    MELO_OPENVOICE_PROVIDER,
    PIPER_PROVIDER,
    PROVIDER_LICENSE_NOTES,
    VIENEU_PROVIDER,
)
from ...config.speaker_profiles import resolve_speaker_profile
from ...config.step_defaults import with_defaults
from ...errors import UserFacingError
from ...common.models import StepId, StepResult, TtsCandidate
from ...steps.step4_tts.service import TextToSpeechService
from ...config.tts_reference import resolve_reference_voice
from ...state import ProjectState
from .common import previous_segments


def execute(
    state: ProjectState,
    settings: dict[str, Any],
    progress: Callable[[int, str], None] | None = None,
) -> StepResult:
    settings = with_defaults(StepId.TTS, settings)
    batch_session_key = str(settings.pop("_batch_model_session", ""))
    provider = str(settings["provider"])
    if provider == VIENEU_PROVIDER and state.target_language != "Vietnamese":
        raise UserFacingError(
            "VieNeu-TTS không phù hợp ngôn ngữ đích",
            f"Project đang dùng ngôn ngữ đích {state.target_language}; VieNeu-TTS dành cho tiếng Việt.",
            "Chọn MeloTTS/OpenVoice hoặc Edge TTS cho ngôn ngữ này.",
        )
    if provider == MELO_OPENVOICE_PROVIDER and state.target_language not in MELO_LANGUAGE_CODES:
        raise UserFacingError(
            "MeloTTS không hỗ trợ ngôn ngữ đích",
            f"MeloTTS không có model cho {state.target_language}.",
            "MeloTTS hỗ trợ English, Spanish, Chinese, Japanese và Korean.",
        )
    reference = str(settings["reference_voice"]).strip()
    raw_profiles = settings["speaker_profiles"]
    speaker_profiles = raw_profiles if isinstance(raw_profiles, dict) else {}
    raw_shared_profile = settings["shared_speaker_profile"]
    shared_profile = raw_shared_profile if isinstance(raw_shared_profile, dict) else {}
    raw_group_profiles = settings["speaker_group_profiles"]
    group_profiles = raw_group_profiles if isinstance(raw_group_profiles, dict) else {}
    references = [reference]
    references.extend(
        str(profile.get("reference_voice", "")).strip()
        for profile in speaker_profiles.values()
        if isinstance(profile, dict)
    )
    references.extend(
        str(profile.get("reference_voice", "")).strip()
        for profile in group_profiles.values()
        if isinstance(profile, dict)
    )
    references.append(str(shared_profile.get("reference_voice", "")).strip())
    references = [item for item in references if item]
    missing_references = [item for item in references if not resolve_reference_voice(item).is_file()]
    if missing_references:
        raise UserFacingError(
            "Không tìm thấy file giọng tham chiếu",
            missing_references[0],
            "Chọn lại file audio tham chiếu còn tồn tại.",
        )
    if references and not bool(settings["voice_consent"]):
        raise UserFacingError(
            "Chưa xác nhận quyền sử dụng giọng",
            "Bạn phải xác nhận có quyền hoặc sự đồng ý của chủ giọng trước khi clone/chuyển giọng.",
            "Đánh dấu ô xác nhận quyền sử dụng giọng rồi chạy lại.",
        )

    segments = previous_segments(state, StepId.TTS)
    if not segments or any(
        segment.duration > 0 and not segment.translated_text.strip()
        for segment in segments
    ):
        raise UserFacingError(
            "Bản dịch đầu vào không hợp lệ",
            "Step 4 cần translated_text cho mọi segment có thời lượng lớn hơn 0.",
            "Chọn lại một output hợp lệ từ Step 3.",
        )
    active_segments = [segment for segment in segments if segment.duration > 0]
    skipped_segments = [segment for segment in segments if segment.duration <= 0]
    if provider == PIPER_PROVIDER:
        missing_models: list[str] = []
        invalid_models: list[tuple[str, str]] = []
        for speaker_id in dict.fromkeys(
            segment.speaker_id.strip() or "SPEAKER_UNKNOWN" for segment in active_segments
        ):
            profile = resolve_speaker_profile(settings, speaker_id)
            model_path = (
                str(profile.get("model_path") or profile.get("voice") or "").strip()
                if isinstance(profile, dict)
                else ""
            )
            if not model_path:
                missing_models.append(speaker_id)
                continue
            model_file = Path(model_path)
            config_file = Path(f"{model_file}.json")
            if model_file.suffix.lower() != ".onnx" or not model_file.is_file():
                invalid_models.append((speaker_id, model_path))
            elif not config_file.is_file():
                invalid_models.append((speaker_id, str(config_file)))
        if missing_models:
            raise UserFacingError(
                "Chưa chọn đủ model Piper",
                "Thiếu model cho: " + ", ".join(missing_models),
                "Chọn model cho từng nhân vật chính/quan trọng và từng nhóm nhân vật phụ đang sử dụng.",
            )
        if invalid_models:
            speaker_id, path = invalid_models[0]
            raise UserFacingError(
                "Model Piper không hợp lệ",
                f"{speaker_id}: {path}",
                "Mỗi model cần file .onnx và file cấu hình .onnx.json nằm cùng thư mục.",
            )
    if (
        provider in {VIENEU_PROVIDER, MELO_OPENVOICE_PROVIDER}
        and not bool(settings["single_voice"])
        and (
        speaker_profiles or group_profiles or shared_profile
        )
    ):
        missing_speakers: list[str] = []
        for speaker_id in dict.fromkeys(
            segment.speaker_id.strip() or "SPEAKER_UNKNOWN" for segment in active_segments
        ):
            profile = resolve_speaker_profile(settings, speaker_id)
            profile_reference = (
                str(profile.get("reference_voice", "")).strip()
                if isinstance(profile, dict)
                else ""
            )
            if not profile_reference and not reference:
                missing_speakers.append(speaker_id)
        if missing_speakers:
            raise UserFacingError(
                "Chưa chọn đủ giọng tham chiếu",
                "Thiếu giọng cho: " + ", ".join(missing_speakers),
                "Chọn reference cho từng nhân vật chính/quan trọng và từng nhóm nhân vật phụ đang sử dụng.",
            )
    now = datetime.now(timezone.utc)
    candidate_id = f"tts-{now.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:6]}"
    candidate_folder = Path(state.workspace_path("generated_audio", candidate_id))
    segment_folder = candidate_folder / "segments"
    manifest_path = candidate_folder / "manifest.json"
    segment_folder.mkdir(parents=True, exist_ok=False)
    try:
        synthesis = None
        if active_segments:
            synthesis = TextToSpeechService(provider, settings).synthesize(
                [
                    {
                        "id": segment.id,
                        "text": segment.translated_text,
                        "speaker_id": segment.speaker_id,
                    }
                    for segment in active_segments
                ],
                segment_folder,
                state.target_language,
                progress,
                session_key=batch_session_key,
            )
            for segment, audio_file, segment_result in zip(
                active_segments, synthesis.files, synthesis.segments, strict=True
            ):
                segment.audio_file = audio_file
                segment.tts_provider = segment_result.provider
                segment.tts_model = segment_result.model
                segment.tts_voice = segment_result.voice
                segment.tts_reference_voice = segment_result.reference_voice
                segment.tts_actual_device = segment_result.actual_device
        for segment in skipped_segments:
            segment.audio_file = ""
            segment.tts_provider = ""
            segment.tts_model = ""
            segment.tts_voice = ""
            segment.tts_reference_voice = ""
            segment.tts_actual_device = ""
        resolved_profiles: dict[str, dict[str, object]] = {}
        segment_provider_settings: dict[int, dict[str, object]] = {}
        if synthesis:
            for segment, segment_result in zip(active_segments, synthesis.segments, strict=True):
                speaker_id = segment.speaker_id.strip() or "SPEAKER_UNKNOWN"
                resolved_profiles[speaker_id] = {
                    "provider": segment_result.provider,
                    "model": segment_result.model,
                    "voice": segment_result.voice,
                    "reference_voice": segment_result.reference_voice,
                    "actual_device": segment_result.actual_device,
                }
                if segment_result.settings:
                    resolved_profiles[speaker_id]["provider_settings"] = segment_result.settings
                    segment_provider_settings[segment.id] = segment_result.settings
        model = synthesis.model if synthesis else str(settings.get("model", provider))
        voice = synthesis.voice if synthesis else str(settings["voice"])
        requested_device = synthesis.requested_device if synthesis else str(settings["device"])
        actual_device = synthesis.actual_device if synthesis else ""
        metadata = {
            "provider": provider,
            "model": model,
            "voice": voice,
            "speed": float(settings["speed"]),
            "tts_auto_normalize": bool(settings["tts_auto_normalize"]),
            "tts_gain_db": float(settings["tts_gain_db"]),
            "requested_device": requested_device,
            "actual_device": actual_device,
            "reference_voice": reference,
            "speaker_profiles": resolved_profiles,
            "requested_speaker_profiles": speaker_profiles,
            "speaker_group_profiles": group_profiles,
            "speaker_profile_assignments": dict(settings["speaker_profile_assignments"]),
            "shared_speaker_profile": shared_profile,
            "provider_settings": {
                key: settings[key]
                for key in (
                    "length_scale",
                    "noise_scale",
                    "noise_w_scale",
                    "volume",
                    "normalize_audio",
                    "temperature",
                    "top_k",
                    "top_p",
                )
                if key in settings
            },
            "voice_rights_confirmed": bool(settings["voice_consent"]),
            "license_note": PROVIDER_LICENSE_NOTES.get(provider, ""),
            "source_translation_candidate_id": state.selected_translation_candidate_id,
            "tts_candidate_id": candidate_id,
            "recommended_tts_candidate_id": candidate_id,
            "generated_segment_count": len(active_segments),
            "skipped_segment_count": len(skipped_segments),
        }
        payload = {
            "version": 2,
            "candidate_id": candidate_id,
            "created_at": now.isoformat(timespec="seconds"),
            **metadata,
            "segments": [
                {
                    "id": segment.id,
                    "start": segment.start,
                    "end": segment.end,
                    "speaker_id": segment.speaker_id,
                    "merge_parts": segment.merge_parts,
                    "source_text": segment.source_text,
                    "translated_text": segment.translated_text,
                    "audio_file": segment.audio_file,
                    "tts_provider": segment.tts_provider,
                    "tts_model": segment.tts_model,
                    "tts_voice": segment.tts_voice,
                    "tts_reference_voice": segment.tts_reference_voice,
                    "tts_actual_device": segment.tts_actual_device,
                    "tts_settings": segment_provider_settings.get(segment.id, {}),
                    "tts_skipped": segment.duration <= 0,
                }
                for segment in segments
            ],
        }
        temporary = manifest_path.with_suffix(".json.part")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(manifest_path)
    except Exception:
        shutil.rmtree(candidate_folder, ignore_errors=True)
        raise

    summary = f"Đã tạo {len(active_segments)} file giọng nói · bỏ qua {len(skipped_segments)} segment 0 giây · {model}"
    if actual_device:
        summary += f" · {actual_device}"
    candidate = TtsCandidate(
        id=candidate_id,
        label=f"{model} · {now.astimezone().strftime('%d/%m/%Y %H:%M:%S')}",
        created_at=now.isoformat(timespec="seconds"),
        path=str(manifest_path),
        folder=str(candidate_folder),
        provider=provider,
        voice=voice,
        segment_count=len(segments),
        summary=summary,
        metadata=metadata,
    )
    return StepResult(
        step=StepId.TTS,
        summary=summary,
        artifacts={"tts_manifest": str(manifest_path), "audio_folder": str(segment_folder)},
        segments=segments,
        metadata=metadata,
        tts_candidates=[candidate],
    )
