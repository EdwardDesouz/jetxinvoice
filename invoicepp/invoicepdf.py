"""Builds the JETXPRES invoice PDF (A4). The title is "GST INVOICE" or
"SERVICE INVOICE" depending on the invoice type."""
import io
import re
from decimal import Decimal

from django.contrib.staticfiles import finders
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

W, H = A4                      # 595.27 x 841.89 pt
BOLD = "Helvetica-Bold"
LEFT = 29.4                    # left edge of the invoice details block
RULE_L, RULE_R = 10, 585       # horizontal rules run from here to here

JOB_X, JOB_W = LEFT, 108        # Job Ref column: left edge and wrap width
DESC_X, DESC_W = 145.0, 210    # Description column: left edge and wrap width

ROW_H = 19                     # height of one item row
TABLE_TOP = 297                # y (from page top) of the table's first rule
TABLE_LIMIT = 541.5            # rows must end above the "Total Payable" line

FROM_NAME = "JETXPRES PTE. LTD."
FROM_ADDRESS = "421, TAGORE INDUSTRIAL AVENUE, #02-05 TAGORE 8, SINGAPORE- 787805"

BANK_DETAILS = [
    ("UEN", "201607529R"),
    ("PAYABLE TO", "JETXPRES PTE. LTD."),
    ("ACCOUNT NUMBER", "3143150389"),
    ("BANK", "UOB"),
    ("BANK CODE", "7375"),
    ("BRANCH CODE", "007"),
    ("SWIFT CODE", "UOVBSGSGXXX"),
    ("ACC TYPE", "CURRENT"),
]

# ---- Header (swirl image + logo image + text) ------------------------------
# Positions are in pixels of the original 2479 x 500 header; PX converts to pt.
PX = W / 2479.0

SWIRL_IMG = "images/invoice_logo_left.png"        # red swirl on the left
SWIRL_BOX = (76, 5, 468, 477)                     # x, top, width, height (px)

LOGO_IMG = "images/JETXPRES.jpg"                  # existing logo, top right
LOGO_BOX = (1948, 126, 367, 205)                  # logo is fitted inside this box

COMPANY_NAME = "JETXPRES PTE LTD"
TAGLINE = "Singapore Customs Trade net front end service provider"

# Fonts for the header text (copy the two .ttf files to static/fonts/).
# If a font file is missing the PDF still builds, using a standard font.
FONT_COMPANY = "Bebas"        # BebasNeue-Regular.ttf  (condensed company name)
FONT_TAGLINE = "Caladea"      # Caladea-Regular.ttf    (serif tagline)
_FONT_FILES = {
    FONT_COMPANY: ("fonts/BebasNeue-Regular.ttf", BOLD),
    FONT_TAGLINE: ("fonts/Caladea-Regular.ttf", "Times-Roman"),
}
_fonts_ready = {}

COMPANY_SIZE, COMPANY_BASELINE = 31.3, 281 * PX    # baseline: pt from page top
TAGLINE_SIZE, TAGLINE_BASELINE = 11.5, 377 * PX
TITLE_SIZE = 15.8
TITLE_BASELINE = 460 * PX
CENTER_X = 1249.5 * PX                            # centre of the header text

# The invoice table only stores invoicetypeid; the views join the invoicetype
# table and pass its type_name as inv["invoicetype"].
# GST INVOICE  : type name contains "GST", or the number starts with "INV-G"
# SERVICE INVOICE: everything else (type "SERVICE", numbers "INV-S ...")
GST_NUMBER_PREFIX = "INV-G"


def _font(name):
    """Register a header font once; fall back to a standard font if missing."""
    if name not in _fonts_ready:
        path, fallback = _FONT_FILES[name]
        try:
            pdfmetrics.registerFont(TTFont(name, finders.find(path)))
            _fonts_ready[name] = name
        except Exception:
            _fonts_ready[name] = fallback
    return _fonts_ready[name]


def invoice_title(inv):
    type_name = str(inv.get("invoicetype") or inv.get("type_name") or "").upper()
    number = str(inv.get("invoiceno") or "").strip().upper()
    if "GST" in type_name or number.startswith(GST_NUMBER_PREFIX):
        return "GST INVOICE"
    return "SERVICE INVOICE"


def _y(top):
    """Convert 'distance from page top' to ReportLab's bottom-up y."""
    return H - top


def _text(c, x, top, s, size=10, font=BOLD):
    """Draw text whose top edge is `top` points from the page top."""
    c.setFont(font, size)
    c.drawString(x, _y(top + size * 0.9), s)


def _money(v):
    return f"{Decimal(v or 0):,.2f}"


def _draw_amount(c, right_x, baseline_y, value, size, fixed_dollar_x, gap=4):
    """Right-align the amount and put '$' just left of it with a gap.
    The '$' stays at fixed_dollar_x unless the number is wide enough to
    need it moved further left."""
    text = _money(value)
    c.setFont(BOLD, size)
    num_w = c.stringWidth(text, BOLD, size)
    dollar_w = c.stringWidth("$", BOLD, size)
    dollar_x = min(fixed_dollar_x, right_x - num_w - gap - dollar_w)
    c.drawString(dollar_x, baseline_y, "$")
    c.drawRightString(right_x, baseline_y, text)


def split_address(address):
    """'2 SIMS CLOSE, #05-08 GEMINI @ SIMS,SINGAPORE 387298'
        -> ['2 SIMS CLOSE, #05-08 GEMINI @ SIMS', 'SINGAPORE 387298']
    A comma followed by a space stays on the same line; a comma with no space
    starts a new line (that is how the addresses are saved in the customer table).
    """
    parts = re.split(r",(?!\s)", address or "")
    return [p.strip() for p in parts if p.strip()]


def _hline(c, top, x1=RULE_L, x2=RULE_R, width=0.76):
    c.setLineWidth(width)
    c.line(x1, _y(top), x2, _y(top))


def _table_header(c, top):
    _hline(c, top)
    _text(c, JOB_X, top + 4.3, "Job Ref")
    _text(c, DESC_X, top + 4.3, "Description")
    _text(c, 369.8, top + 4.3, "Qty")
    _text(c, 426.8, top + 4.3, "Unit Price $")
    _text(c, 511.5, top + 3.8, "Total Amount")
    _hline(c, top + 16.5)
    return top + 16.5


def _draw_header(c, inv):
    x, top, w, h = SWIRL_BOX
    c.drawImage(finders.find(SWIRL_IMG), x * PX, _y((top + h) * PX),
                width=w * PX, height=h * PX, mask="auto")

    # logo: keep its own proportions, fit inside LOGO_BOX
    x, top, w, h = LOGO_BOX
    logo = ImageReader(finders.find(LOGO_IMG))
    iw, ih = logo.getSize()
    scale = min(w / iw, h / ih)
    lw, lh = iw * scale * PX, ih * scale * PX
    c.drawImage(logo, (x + w / 2) * PX - lw / 2, _y((top + h / 2) * PX) - lh / 2,
                width=lw, height=lh)

    c.setFont(_font(FONT_COMPANY), COMPANY_SIZE)
    c.drawCentredString(CENTER_X, _y(COMPANY_BASELINE), COMPANY_NAME)
    c.setFont(_font(FONT_TAGLINE), TAGLINE_SIZE)
    c.drawCentredString(CENTER_X, _y(TAGLINE_BASELINE), TAGLINE)
    c.setFont(BOLD, TITLE_SIZE)
    c.drawCentredString(CENTER_X, _y(TITLE_BASELINE), invoice_title(inv))


def _first_page_top(c, inv):
    _draw_header(c, inv)

    created = inv.get("creationdate")
    issued = created.strftime("%d/%m/%Y") if created else ""
    _text(c, LEFT, 127.4, f"Invoice No: {inv.get('invoiceno') or ''}", 10.6)
    _text(c, LEFT, 139.5, f"Reference: {inv.get('reference') or ''}", 10.6)
    _text(c, LEFT, 151.5, f"Issued : {issued}", 10.6)

    _hline(c, 179.7)
    _text(c, LEFT, 184.5, "From")
    _text(c, 143.5, 184.5, f": {FROM_NAME}")
    _text(c, LEFT, 199.5, "Address")
    _text(c, 143.5, 199.5, f": {FROM_ADDRESS}")
    _hline(c, 212.4)

    # To: customer name, then the address (one line per comma-split part)
    _text(c, LEFT, 226.0, "To:", 10.6)
    top = 238.2
    _text(c, LEFT, top, (inv.get("customername") or "").upper(), 10.6)
    for line in split_address(inv.get("address")):
        top += 12.05
        _text(c, LEFT, top, line.upper(), 10.6)


def _footer(c, total):
    _text(c, 362.7, 546.6, "Total Payable Amount SGD", 11)
    _draw_amount(c, 575, _y(546.6 + 11 * 0.9), total, 11, fixed_dollar_x=521)

    top = 625.0
    for label, value in BANK_DETAILS:
        _text(c, LEFT, top, label)
        _text(c, 144.0, top, f": {value}")
        top += 11.5

    c.setFont(BOLD, 10)
    c.drawCentredString(487, _y(625.0 + 9), "For Immediate Transfer")
    qr = finders.find("images/paynow_qr.jpg")
    c.drawImage(qr, 450.9, _y(710.3), width=72, height=73.4)
    c.drawCentredString(487, _y(717.0 + 9), "PayNow UEN")

    c.setFont(BOLD, 7.8)
    cx = W / 2
    for top, s in [
        (743.9, "If you any questions, please"),
        (753.8, "contact"),
        (763.5, "finance@jetxpres.com"),
        (773.3, "Thank You for your Business"),
        (794.1, "JETXPRES PTE. LTD."),
        (806.4, "7, Aug Mo Kio Avenue 9, #01-03,"),
        (816.1, "Singapore 569761"),
        (828.3, "Jetxpres.com"),
    ]:
        c.drawCentredString(cx, _y(top + 7), s)
    # underline the e-mail address
    w = c.stringWidth("finance@jetxpres.com", BOLD, 7.8)
    c.setLineWidth(0.5)
    c.line(cx - w / 2, _y(770.5), cx + w / 2, _y(770.5))


def build_invoice_pdf(inv, items):
    """inv: dict from the invoice table. items: list of dicts
    (description, qty, unitprice, amount). Returns the PDF as bytes."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Invoice {inv.get('invoiceno') or ''}")

    _first_page_top(c, inv)
    y = _table_header(c, TABLE_TOP)          # y = top of the first row

    job_ref = (inv.get("referenceno") or "").upper()
    total = Decimal(0)

    ref_lines = simpleSplit(job_ref, BOLD, 9, JOB_W) or [""]

    for it in items:
        desc_lines = simpleSplit((it["description"] or "").upper(), BOLD, 9, DESC_W)
        n = max(len(ref_lines), len(desc_lines))
        row_h = max(ROW_H, n * 10.5 + 8.5)

        if y + row_h > TABLE_LIMIT:          # no room: continue on a new page
            c.showPage()
            y = _table_header(c, 40)

        # Job Ref and Description are separate columns
        text_top = y + 6
        c.setFont(BOLD, 9)
        for i, line in enumerate(ref_lines):
            c.drawString(JOB_X, _y(text_top + 8.1 + i * 10.5), line)
        for i, line in enumerate(desc_lines):
            c.drawString(DESC_X, _y(text_top + 8.1 + i * 10.5), line)

        c.drawCentredString(376, _y(text_top + 8.1), str(it["qty"]))
        c.drawCentredString(447, _y(text_top + 8.1), _money(it["unitprice"]))
        _draw_amount(c, 568, _y(text_top + 8.1), it["amount"], 9,
                     fixed_dollar_x=520)

        y += row_h
        _hline(c, y)
        total += Decimal(it["amount"] or 0)

    # empty ruled rows, like the sample
    while y + ROW_H <= TABLE_LIMIT + 0.1:
        y += ROW_H
        _hline(c, y)

    _footer(c, total)
    c.save()
    return buf.getvalue()