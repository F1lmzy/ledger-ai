"""Display-space scoring. Report only aggregate counts, never evidence text."""

from .score import ratio


def route(page):
    if page["borderless"]:
        return "table"
    if page["ocr"]:
        return "scan"
    return "native" if page["native_chars"] else "blank"


def overlap(box, expected):
    left, top, right, bottom = expected
    width = max(0, min(right, box.x1) - max(left, box.x0))
    height = max(0, min(bottom, box.y1) - max(top, box.y0))
    area = (right - left) * (bottom - top)
    actual = (box.x1 - box.x0) * (box.y1 - box.y0)
    return width * height / (area + actual - width * height)


def measure(item, routes, fields):
    pages = {p["page"]: route(p) for p in item.inventory["pages"]}
    routing = [pages.get(n) == expected for n, expected in enumerate(routes, 1)]
    routing.extend(False for n in pages if not 1 <= n <= len(routes))
    candidates = [
        (s.text, s.locator.page, s.locator.bboxes[0].grid_bbox)
        for s in item.spans if getattr(s.locator, "crop_blob_sha256", None)
    ]
    aligned, exact = [], []
    for page, text, rect in fields:
        nearby = [(overlap(box, rect), value) for value, n, box in candidates if n == page]
        iou, value = max(nearby, default=(0, None))
        aligned.append(iou >= 0.8)
        exact.append(iou >= 0.8 and value == text)
    return dict(routing=ratio(routing), critical=ratio(exact),
                missed=len(fields) - sum(aligned), crops=ratio(aligned))
