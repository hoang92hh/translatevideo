"""Pick and preview the area used to replace subtitles on a video frame."""

from typing import Any

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen

from ...ui.video_frame_preview import FrameRegion, FrameRegionPicker, RegionCanvas
from .subtitle_style import (
    DEFAULT_SUBTITLE_REGION, fit_subtitle_dimensions, subtitle_dimensions, subtitle_pixel_box,
)


class _SubtitleCanvas(RegionCanvas):
    def __init__(self, *, blur_only: bool) -> None:
        super().__init__()
        self.blur_only = blur_only
        self.settings: dict[str, Any] = {}
        self._preview_key = None
        self._processed = QImage()

    def paint_region(self, painter: QPainter, overlay: QRectF) -> None:
        separate_blur = self.settings.get("subtitle_blur_separate", False)
        show_effect = (
            separate_blur if self.blur_only
            else self.settings.get("subtitle_blur_original") and not separate_blur
        )
        if not show_effect or self.region is None:
            super().paint_region(painter, overlay)
            return

        width, height = self.image.width(), self.image.height()
        left, top, right, bottom = subtitle_pixel_box(self.region, width, height)
        crop = QRect(left, top, right - left, bottom - top)
        display_width = max(1, min(crop.width(), round(overlay.width())))
        display_height = max(1, min(crop.height(), round(overlay.height())))
        restore_background = self.blur_only and self.settings.get("subtitle_restore_background", False)
        strength = 0 if restore_background else int(self.settings["subtitle_blur_strength"])
        key = (self.image.cacheKey(), self.region, display_width, display_height, restore_background, strength)
        if key != self._preview_key:
            if restore_background:
                self._processed = self._restore_preview(crop, display_width, display_height)
            else:
                self._processed = self._blur_preview(crop, display_width, display_height, strength)
            self._preview_key = key

        painter.save()
        painter.setClipRect(overlay, Qt.ClipOperation.IntersectClip)
        painter.drawImage(overlay, self._processed)
        if not self.blur_only:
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

    def _restore_preview(self, crop: QRect, width: int, height: int) -> QImage:
        import numpy as np

        frame = self.image.convertToFormat(QImage.Format.Format_RGB888)
        rows = np.frombuffer(frame.constBits(), dtype=np.uint8).reshape(frame.height(), frame.bytesPerLine())
        pixels = rows[:, :frame.width() * 3].reshape(frame.height(), frame.width(), 3)
        columns = np.linspace(crop.left(), crop.right(), width).round().astype(int)
        lines = np.linspace(crop.top(), crop.bottom(), height).round().astype(int)
        left = pixels[lines, max(0, crop.left() - 1)][:, None, :]
        right = pixels[lines, min(frame.width() - 1, crop.right() + 1)][:, None, :]
        top = pixels[max(0, crop.top() - 1), columns][None, :, :]
        bottom = pixels[min(frame.height() - 1, crop.bottom() + 1), columns][None, :, :]

        x = ((np.arange(width) + 0.5) / width)[None, :, None]
        y = ((np.arange(height) + 0.5) / height)[:, None, None]
        horizontal = left * (1 - x) + right * x
        vertical = top * (1 - y) + bottom * y
        horizontal_distance = np.minimum(x, 1 - x) * crop.width()
        vertical_distance = np.minimum(y, 1 - y) * crop.height()
        horizontal_weight = vertical_distance / (horizontal_distance + vertical_distance)
        restored = np.rint(horizontal * horizontal_weight + vertical * (1 - horizontal_weight)).astype(np.uint8)
        return QImage(restored.data, width, height, restored.strides[0], QImage.Format.Format_RGB888).copy()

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
    def __init__(self, *, blur_only: bool = False) -> None:
        canvas = _SubtitleCanvas(blur_only=blur_only)
        frame_hint = (
            "Tua đến chỗ có chữ gốc rồi kéo để khoanh vùng cần xử lý." if blur_only
            else "Tua đến chỗ có chữ gốc và kéo để khoanh vùng. Khi kéo, khung hiện hình gốc để dễ căn."
        )
        super().__init__(
            "Hãy chọn video trong Project & Input để xem trước.",
            frame_hint,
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
