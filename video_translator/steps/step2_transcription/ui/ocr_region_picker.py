"""Select a subtitle crop directly on a frame of the project's first video."""

from ....ui.video_frame_preview import FrameRegionPicker


class OcrRegionPicker(FrameRegionPicker):
    def __init__(self) -> None:
        super().__init__(
            "Hãy chọn video trong Project & Input để khoanh vùng OCR.",
            "Tua đến đoạn có phụ đề rồi kéo chuột để khoanh vùng.",
        )
