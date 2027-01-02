"""Pictures of parts of a page (diagrams, scanned boards) as small PNGs.

Most chess books print their diagrams in black and white, and a gray PNG of one is about half the size of the
color PNG: the EPUB is mostly these pictures. A picture with color in it (a colored board, a red arrow) stays
in color.
"""

import pymupdf

CHECK_DPI = 72  # the color check looks at a small rendering: cheap, and a colored line still shows in it
CHROMA = 40  # a pixel whose channels differ by more than this (of 255) has color
COLORED_SHARE = 0.002  # a picture with more colored pixels than this share keeps its color


def colored(page: pymupdf.Page, clip: pymupdf.Rect) -> bool:
    """Whether the part ``clip`` of ``page`` has color in it, rather than only grays."""
    pix = page.get_pixmap(clip=clip, dpi=CHECK_DPI, colorspace=pymupdf.csRGB, alpha=False)
    samples = pix.samples
    count = 0
    for r, g, b in zip(samples[0::3], samples[1::3], samples[2::3], strict=True):
        if max(r, g, b) - min(r, g, b) > CHROMA:
            count += 1
    return count > COLORED_SHARE * pix.width * pix.height


def png(page: pymupdf.Page, clip: pymupdf.Rect, dpi: int) -> bytes:
    """The part ``clip`` of ``page`` drawn at ``dpi``, as PNG: in gray when it has no color."""
    space = pymupdf.csRGB if colored(page, clip) else pymupdf.csGRAY
    return page.get_pixmap(clip=clip, dpi=dpi, colorspace=space, alpha=False).tobytes("png")
