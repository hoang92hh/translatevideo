"""Pick and preview the area used to replace subtitles on a video frame."""

from typing import Any

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen

from ...ui.video_frame_preview import FrameRegion, FrameRegionPicker, RegionCanvas
from .subtitle_style import (
    DEFAULT_SUBTITLE_REGION, fit_subtitle_dimensions, subtitle_dimensions, subtitle_pixel_box,
)


class _SubtitleCanvas(RegionCanvas):
    def __init__(self) -> None:
        super().__init__()
        self.settings: dict[str, Any] = {}
        self._blur_key = None
        self._blurred = QImage()

    def paint_region(self, painter: QPainter, overlay: QRectF) -> None:
        if not self.settings.get("subtitle_blur_original") or self.region is None:
            super().paint_region(painter, overlay)
            return

        width, height = self.image.width(), self.image.height()
        left, top, right, bottom = subtitle_pixel_box(self.region, width, height)
        crop = QRect(left, top, right - left, bottom - top)
        display_width = max(1, min(crop.width(), round(overlay.width())))
        display_height = max(1, min(crop.height(), round(overlay.height())))
        strength = int(self.settings["subtitle_blur_strength"])
        key = (self.image.cacheKey(), self.region, display_width, display_height, strength)
        if key != self._blur_key:
            self._blurred = self._blur_preview(crop, display_width, display_height, strength)
            self._blur_key = key

        painter.save()
        painter.setClipRect(overlay, Qt.ClipOperation.IntersectClip)
        painter.drawImage(overlay, self._blurred)
        self._paint_sample(painter, overlay, crop, height)
        painter.restore()
        self.draw_region_outline(painter, overlay, Qt.BrushStyle.NoBrush)

    def _blur_preview(self, crop: QRect, width: int, height: int, strength: int) -> QImage:
        import cv2
        import numpy as np

        patch = self.image.copy(crop).scaled(
            width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
        ).convertToFormat(QImage.Format.Format_RGB888)
        rows = np.frombuffer(patch.constBits(), dtype=np.uint8).reshape(height, patch.bytesPerLine())
        pixels = rows[:, :width * 3].reshape(height, width, 3)
        blurred = cv2.GaussianBlur(
            pixels, (0, 0), strength * width / crop.width(), sigmaY=strength * height / crop.height(),
        )
        return QImage(blurred.data, width, height, blurred.strides[0], QImage.Format.Format_RGB888).copy()

    def _paint_sample(self, painter: QPainter, overlay: QRectF, crop: QRect, frame_height: int) -> None:
        settings = self.settings
        size, outline, shadow = fit_subtitle_dimensions(
            *subtitle_dimensions(settings, frame_height), crop.width(), crop.height(),
        )
        scale = overlay.height() / crop.height()
        font = QFont(settings["subtitle_font"])
        font.setPixelSize(max(1, round(size * scale)))
        font.setBold(settings["subtitle_bold"])
        font.setItalic(settings["subtitle_italic"])
        font.setUnderline(settings["subtitle_underline"])
        font.setStrikeOut(settings["subtitle_strikeout"])
        text = QPainterPath()
        text.addText(0, 0, font, "Phụ đề mới")
        bounds = text.boundingRect()
        center = overlay.center()
        text.translate(center.x() - bounds.center().x(), center.y() - bounds.center().y())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if shadow:
            color = QColor(settings["subtitle_shadow_color"])
            color.setAlpha(127)
            painter.fillPath(text.translated(shadow * scale, shadow * scale), color)
        if outline:
            painter.strokePath(text, QPen(QColor(settings["subtitle_outline_color"]), 2 * outline * scale))
        painter.fillPath(text, QColor(settings["subtitle_text_color"]))


class SubtitlePositionPicker(FrameRegionPicker):
    def __init__(self) -> None:
        canvas = _SubtitleCanvas()
        super().__init__(
            "Hãy chọn video trong Project & Input để xem trước.",
            "Tua đến chỗ có chữ gốc và kéo để khoanh vùng. Khi kéo, khung hiện hình gốc để dễ căn.",
            compact=True,
            canvas=canvas,
        )
        self.preview_canvas = canvas
        self.load_region(None)

    def load_region(self, region: FrameRegion | None) -> None:
        self.set_region(region if region is not None else DEFAULT_SUBTITLE_REGION)

    def set_preview_settings(self, settings: dict[str, Any]) -> None:
        self.preview_canvas.settings = settings
        self.preview_canvas.update()
