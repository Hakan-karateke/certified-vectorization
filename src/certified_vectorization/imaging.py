"""Converts an image into a fixed-size binary pixel plane."""

from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageOps

CANVAS_SIZE = 1000


def normalize_image(
    path: str | Path | BinaryIO, threshold: int, padding: int, working_size: int | None = None
) -> tuple[NDArray[np.bool_], dict[str, Any]]:
    """Places the black shape onto a white square working plane.

    If working_size is not given (default) the image is not resampled: the plane
    side is max(width, height) + 2·padding pixels, the scale is exactly 1 and one
    working unit is one source pixel. If working_size is given (legacy behaviour,
    e.g. 1000) the shape is scaled to that side preserving aspect ratio; in that case
    the guarantees refer to the resampled binary image.

    Args:
        path: File path of a raster image that Pillow can open.
        threshold: 0..254 gray threshold; equal or lower values belong to the shape.
        padding: Minimum pixel margin to leave on each side.

    Returns:
        A mask whose True values are black pixels, and transform metadata.

    Raises:
        ValueError: If the image is animated or no shape remains after thresholding.
        OSError: If the file cannot be read or has an unsupported format.
    """
    with Image.open(path) as source:
        if getattr(source, "n_frames", 1) != 1:
            raise ValueError("Use a single-frame image; animation is not supported.")
        raw_size = list(source.size)
        exif_orientation = int(source.getexif().get(274, 1))
        oriented = ImageOps.exif_transpose(source).convert("RGBA")
        # Transparent regions must not turn black; first composite onto a white background.
        white = Image.new("RGBA", oriented.size, "white")
        gray = Image.alpha_composite(white, oriented).convert("L")
        width, height = gray.size
        binary = Image.fromarray(np.where(np.asarray(gray) <= threshold, 0, 255).astype("uint8"))
        if working_size:
            side = int(working_size)
            scale = (side - 2 * padding) / max(width, height)
            new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
            # Binary classification first, then nearest: no new gray levels are produced.
            resized = binary.resize(new_size, Image.Resampling.NEAREST)
        else:
            side = max(width, height) + 2 * padding
            new_size = (width, height)
            resized = binary
        offset = ((side - new_size[0]) // 2, (side - new_size[1]) // 2)
        canvas = Image.new("L", (side, side), 255)
        canvas.paste(resized, offset)
        mask = np.asarray(canvas) == 0
    if not mask.any():
        raise ValueError("No black pixels found after thresholding and scaling.")
    metadata = {
        "raw_source_size": raw_size,
        "exif_orientation": exif_orientation,
        "exif_applied": exif_orientation != 1,
        "source_size": [width, height],
        "canvas_size": [side, side],
        "resized_size": list(new_size),
        "scale_x": new_size[0] / width,
        "scale_y": new_size[1] / height,
        "offset_top_left": list(offset),
        "coordinate_domain": [0, side],
        "coordinate_convention": f"x right, y up; pixel (r,c) = [c,c+1] × [{side - 1}-r,{side}-r]",
        "foreground_pixels": int(mask.sum()),
        "resampling": "threshold_then_nearest" if working_size else "none",
        "threshold_method": "global_inclusive",
        "threshold": threshold,
        "pixel_geometry": "unit_square_edges",
        "source_transform_applies_to": "EXIF-oriented continuous pixel edges",
        "source_to_working": [
            [new_size[0] / width, 0, offset[0]],
            [0, -new_size[1] / height, side - offset[1]],
            [0, 0, 1],
        ],
        "working_to_source": [
            [width / new_size[0], 0, -offset[0] * width / new_size[0]],
            [0, -height / new_size[1], (side - offset[1]) * height / new_size[1]],
            [0, 0, 1],
        ],
    }
    return mask, metadata
