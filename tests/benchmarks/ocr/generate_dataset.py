"""Генератор синтетического корпоративного OCR-датасета (без клиентских данных).

Рисует обезличенные UI-экраны в стиле 1С / браузерных ошибок / таблиц / кода.
Запуск:
    uv run python -m tests.benchmarks.ocr.generate_dataset
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
DATASET = ROOT / "datasets" / "dios-ocr-v1"
IMAGES = DATASET / "images"
GROUND_TRUTH = DATASET / "ground_truth"
MANIFEST = DATASET / "manifest.jsonl"


@dataclass(frozen=True)
class Sample:
    id: str
    category: str
    image: str
    ground_truth: str
    languages: tuple[str, ...]
    identifiers: tuple[str, ...] = ()
    notes: str = ""


def _font(size: int = 16) -> ImageFont.ImageFont:
    for name in (
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ):
        path = Path(name)
        if path.is_file():
            return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def _save_png(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")


def _draw_window(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], title: str, font) -> None:
    x0, y0, x1, y1 = box
    draw.rectangle(box, fill=(245, 245, 245), outline=(80, 80, 80), width=2)
    draw.rectangle((x0, y0, x1, y0 + 28), fill=(55, 95, 145))
    draw.text((x0 + 10, y0 + 6), title, fill=(255, 255, 255), font=font)


def make_1c_form(sample_id: str, *, err_code: str) -> tuple[Image.Image, str, tuple[str, ...]]:
    image = Image.new("RGB", (900, 560), (230, 230, 230))
    draw = ImageDraw.Draw(image)
    title_font = _font(18)
    body = _font(15)
    _draw_window(draw, (40, 40, 860, 520), "1С:Предприятие — Документы", title_font)

    lines = [
        "Организация: ООО «Демо Торг»",
        "Контрагент: АО «СеверСнаб»",
        f"Номер документа: УТ-{sample_id[-3:]}-2026",
        "Сумма: 125 480,50 RUB",
        f"Статус: Ошибка проведения — {err_code}",
        "Комментарий: Недостаточно прав на склад Основной",
    ]
    y = 90
    for line in lines:
        draw.text((60, y), line, fill=(20, 20, 20), font=body)
        y += 32

    draw.rectangle((60, 320, 820, 480), fill=(255, 255, 255), outline=(120, 120, 120))
    draw.text((70, 335), "Табличная часть", fill=(40, 40, 40), font=body)
    for i, row in enumerate(("Товар А-100", "Товар Б-220", "Услуга В-015"), start=1):
        draw.text((70, 365 + i * 28), f"{i}. {row}    qty=2    price=1000.00", fill=(30, 30, 30), font=body)

    text = "\n".join(lines)
    return image, text, (err_code, f"УТ-{sample_id[-3:]}-2026")


def make_browser_error(sample_id: str, *, err_code: str) -> tuple[Image.Image, str, tuple[str, ...]]:
    image = Image.new("RGB", (800, 500), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    font = _font(18)
    small = _font(14)
    draw.rectangle((0, 0, 800, 48), fill=(40, 40, 40))
    draw.text((16, 12), "https://demo.corp.local/app/orders", fill=(220, 220, 220), font=small)
    draw.text((40, 90), "Ошибка приложения", fill=(180, 30, 30), font=_font(28))
    lines = [
        f"Код ошибки: {err_code}",
        "Request-Id: req-demo-88421",
        "Сообщение: Timeout while calling BillingService",
        "Trace: BillingClient.GetInvoice → 504 Gateway Timeout",
    ]
    y = 150
    for line in lines:
        draw.text((40, y), line, fill=(20, 20, 20), font=font)
        y += 36
    text = "\n".join(["Ошибка приложения", *lines])
    return image, text, (err_code, "req-demo-88421")


def make_code_screen(sample_id: str) -> tuple[Image.Image, str, tuple[str, ...]]:
    image = Image.new("RGB", (860, 480), (30, 32, 40))
    draw = ImageDraw.Draw(image)
    font = _font(15)
    code_lines = [
        "def process_order(order_id: str) -> None:",
        "    invoice = billing.get_invoice(order_id)",
        "    if invoice.status == 'FAILED':",
        f"        raise DomainError('ERR-{sample_id[-4:]}')",
        "    warehouse.reserve(invoice.items)",
        "    return None",
    ]
    y = 40
    for line in code_lines:
        draw.text((30, y), line, fill=(200, 220, 180), font=font)
        y += 28
    text = "\n".join(code_lines)
    return image, text, (f"ERR-{sample_id[-4:]}",)


def make_table(sample_id: str) -> tuple[Image.Image, str, tuple[str, ...]]:
    image = Image.new("RGB", (920, 420), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    font = _font(14)
    headers = ("SKU", "Наименование", "Кол-во", "Сумма")
    rows = [
        ("SKU-1001", "Кабель HDMI 2.0", "12", "18 600"),
        ("SKU-2044", "Монитор 27\"", "3", "89 970"),
        ("SKU-3310", "Клавиатура", "25", "37 500"),
        (f"SKU-{sample_id[-4:]}", "Мышь офисная", "40", "24 000"),
    ]
    draw.text((20, 16), "Прайс / остатки — демо", fill=(20, 20, 20), font=_font(18))
    y = 60
    x_positions = (20, 140, 520, 680)
    for i, header in enumerate(headers):
        draw.text((x_positions[i], y), header, fill=(0, 0, 0), font=font)
    y = 90
    draw.line((20, y, 900, y), fill=(160, 160, 160), width=1)
    y = 100
    for row in rows:
        for i, cell in enumerate(row):
            draw.text((x_positions[i], y), cell, fill=(30, 30, 30), font=font)
        y += 36
    text = "\n".join(["\t".join(headers), *["\t".join(r) for r in rows]])
    return image, text, tuple(r[0] for r in rows)


def make_document_scan(sample_id: str) -> tuple[Image.Image, str, tuple[str, ...]]:
    image = Image.new("RGB", (700, 900), (248, 244, 230))
    draw = ImageDraw.Draw(image)
    font = _font(16)
    lines = [
        "АКТ СВЕРКИ № АС-77",
        "Дата: 13.05.2026",
        "Сторона 1: ООО «Демо Торг»",
        "Сторона 2: ИП Иванов И.И.",
        f"Идентификатор: DOC-{sample_id[-5:]}",
        "Итоговая задолженность: 0,00 RUB",
        "Подпись _____________   М.П.",
    ]
    y = 60
    for line in lines:
        draw.text((50, y), line, fill=(10, 10, 10), font=font)
        y += 40
    return image, "\n".join(lines), (f"DOC-{sample_id[-5:]}", "АС-77")


def make_empty() -> tuple[Image.Image, str, tuple[str, ...]]:
    image = Image.new("RGB", (640, 400), (240, 240, 240))
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 600, 360), outline=(180, 180, 180), width=2)
    return image, "", ()


def make_rotated_error(sample_id: str, *, err_code: str) -> tuple[Image.Image, str, tuple[str, ...]]:
    base, text, ids = make_browser_error(sample_id, err_code=err_code)
    return base.rotate(90, expand=True), text, ids


def _write_gt(path: Path, *, text: str, identifiers: tuple[str, ...], width: int, height: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "text": text,
                "identifiers": list(identifiers),
                "width": width,
                "height": height,
                "lines": [line for line in text.splitlines() if line.strip()],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def generate() -> list[Sample]:
    IMAGES.mkdir(parents=True, exist_ok=True)
    GROUND_TRUTH.mkdir(parents=True, exist_ok=True)
    samples: list[Sample] = []

    specs: list[tuple[str, str, object]] = []
    for i in range(1, 9):
        specs.append((f"1c-{i:03d}", "1c-interface", lambda i=i: make_1c_form(f"1c-{i:03d}", err_code=f"ERR-104{i:02d}")))
    for i in range(1, 7):
        specs.append(
            (f"browser-{i:03d}", "browser-error", lambda i=i: make_browser_error(f"browser-{i:03d}", err_code=f"HTTP-50{i}"))
        )
    for i in range(1, 5):
        specs.append((f"code-{i:03d}", "code-screen", lambda i=i: make_code_screen(f"code-{i:03d}")))
    for i in range(1, 5):
        specs.append((f"table-{i:03d}", "table", lambda i=i: make_table(f"table-{i:03d}")))
    for i in range(1, 5):
        specs.append((f"doc-{i:03d}", "document", lambda i=i: make_document_scan(f"doc-{i:03d}")))
    for i in range(1, 4):
        specs.append((f"empty-{i:03d}", "no-text", lambda: make_empty()))
    for i in range(1, 4):
        specs.append(
            (
                f"rotated-{i:03d}",
                "rotated",
                lambda i=i: make_rotated_error(f"rotated-{i:03d}", err_code=f"ROT-{i:03d}"),
            )
        )

    for sample_id, category, factory in specs:
        image, text, identifiers = factory()
        image_rel = f"images/{sample_id}.png"
        gt_rel = f"ground_truth/{sample_id}.json"
        _save_png(image, DATASET / image_rel)
        _write_gt(DATASET / gt_rel, text=text, identifiers=identifiers, width=image.width, height=image.height)
        samples.append(
            Sample(
                id=sample_id,
                category=category,
                image=image_rel,
                ground_truth=gt_rel,
                languages=("en", "ru"),
                identifiers=identifiers,
                notes="synthetic corporate UI; no real customer data",
            )
        )

    with MANIFEST.open("w", encoding="utf-8") as fh:
        for sample in samples:
            fh.write(json.dumps(asdict(sample), ensure_ascii=False) + "\n")

    meta = {
        "name": "dios-ocr-v1",
        "version": 1,
        "samples": len(samples),
        "license": "synthetic-internal",
        "description": "Synthetic corporate OCR fixtures (1C-like, browser errors, tables, code, docs).",
    }
    (DATASET / "README.md").write_text(
        "# dios-ocr-v1\n\n"
        "Синтетический датасет для сравнения RapidOCR и Yandex OCR.\n\n"
        f"- samples: {len(samples)}\n"
        "- без персональных/клиентских данных\n"
        "- ground truth: полный текст + exact identifiers\n",
        encoding="utf-8",
    )
    (DATASET / "dataset.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return samples


def main() -> None:
    samples = generate()
    print(f"Generated {len(samples)} samples → {DATASET}")


if __name__ == "__main__":
    main()
