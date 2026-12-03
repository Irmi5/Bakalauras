from datetime import date, datetime
from pathlib import Path

import pymupdf as fitz

TEMPLATE = Path(__file__).resolve().parent / 'pdf_templates' / 'retiva_nl.pdf'
# The bundled font comes first, so PDFs never depend on what is installed on the server.
FONT_CANDIDATES = (
    Path(__file__).resolve().parent / 'fonts' / 'DejaVuSans.ttf',
    Path('C:/Windows/Fonts/arial.ttf'),
    Path('C:/Windows/Fonts/calibri.ttf'),
    Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
    Path('/usr/local/share/fonts/DejaVuSans.ttf'),
    Path('/Library/Fonts/Arial Unicode.ttf'),
)


def _value(record, key):
    value = record.get(key)
    return '' if value is None else str(value).strip()


def _date(value):
    if not value:
        return ''
    if isinstance(value, (datetime, date)):
        return value.strftime('%d.%m.%Y')
    try:
        return date.fromisoformat(str(value)[:10]).strftime('%d.%m.%Y')
    except ValueError:
        return str(value)


def _number(value):
    if value in (None, ''):
        return ''
    return format(float(value), '.3f').rstrip('0').rstrip('.')


def _text(page, x0, y0, x1, y1, value, size=8.4, min_size=6.1, centered=False):
    if value is None or str(value).strip() == '':
        return
    rect = fitz.Rect(x0, y0, x1, y1)
    text = str(value).strip()
    for font_size in (size, size - .4, size - .8, size - 1.2, size - 1.6, min_size):
        if font_size < min_size:
            continue
        shape = page.new_shape()
        remaining = shape.insert_textbox(rect, text, fontsize=font_size, fontname='LaistaFont',
            lineheight=1.16, color=(0.08, 0.08, 0.08), align=1 if centered else 0)
        if remaining >= 0:
            shape.commit(overlay=True)
            return
    raise ValueError(f'PDF field text does not fit: {text[:55]}')


def _circle(page, x, y, active=False, r=5.6):
    center = fitz.Point(x, y)
    page.draw_circle(center, r, color=(0.12, 0.12, 0.12), width=.9, overlay=True)
    if active:
        page.draw_circle(center, r - 2.3, color=(0, 0, 0), fill=(0, 0, 0), overlay=True)


def _choice(page, key, record, no_point, yes_point):
    answer = _value(record, key).lower()
    _circle(page, *no_point, active=answer == 'no')
    _circle(page, *yes_point, active=answer == 'yes')


def _check(page, x, y, active, size=9):
    rect = fitz.Rect(x, y, x + size, y + size)
    page.draw_rect(rect, color=(0, 0, 0), width=.75)
    if active:
        page.draw_line((x + 1.5, y + size * .5), (x + size * .43, y + size - 2), color=(0, 0, 0), width=1.4)
        page.draw_line((x + size * .43, y + size - 2), (x + size - 1, y + 1.8), color=(0, 0, 0), width=1.4)


def _font(page):
    for candidate in FONT_CANDIDATES:
        if candidate.is_file():
            page.insert_font(fontname='LaistaFont', fontfile=str(candidate))
            return
    raise RuntimeError('Unicode font not found. Install Arial or DejaVu Sans on the server.')


def _append_notes(doc, record):
    entries = [
        ('Agency notes / Agenturos pastabos', _value(record, 'agency_notes')),
    ]
    entries = [(name, value) for name, value in entries if value]
    if not entries:
        return
    font_file = next((candidate for candidate in FONT_CANDIDATES if candidate.is_file()), None)
    if font_file is None:
        raise RuntimeError('Unicode font not found')
    measure = fitz.Font(fontfile=str(font_file))
    page = None
    top = 0

    def new_page():
        nonlocal page, top
        page = doc.new_page(width=595.32, height=841.92)
        _font(page)
        _text(page, 43, 55, 558, 92, 'Additional assignment information / Papildoma informacija',
            size=13, min_size=12)
        top = 110

    new_page()
    for heading, content in entries:
        if top > 715:
            new_page()
        _text(page, 43, top, 555, top + 30, heading, size=10)
        top += 33
        for paragraph in content.replace('\r\n', '\n').split('\n'):
            words = paragraph.split()
            lines = []
            current = ''
            for word in words:
                candidate = f'{current} {word}'.strip()
                if measure.text_length(candidate, fontsize=8.8) > 496 and current:
                    lines.append(current)
                    current = word
                else:
                    current = candidate
            if current:
                lines.append(current)
            if not lines:
                lines.append(' ')
            for line in lines:
                if top > 759:
                    new_page()
                _text(page, 43, top, 553, top + 19, line, size=8.8, min_size=7.5)
                top += 14
            top += 8
        top += 22


def is_retiva(record):
    name = _value(record, 'employer_name').lower()
    return 'retiva' in name


def create_confirmation_pdf(record):
    if not is_retiva(record):
        raise ValueError('The RETIVA template must not be used for a different employer')
    if not TEMPLATE.is_file():
        raise FileNotFoundError(f'Missing PDF template: {TEMPLATE}')
    doc = fitz.open(TEMPLATE)
    if len(doc) != 4:
        raise ValueError('Expected four-page RETIVA PDF template')
    for page in doc:
        widgets = list(page.widgets() or [])
        for widget in widgets:
            page.delete_widget(widget)
        _font(page)

    p = doc[0]
    surname = _value(record, 'last_name')
    given = _value(record, 'first_name')
    _text(p, 237, 288, 561, 328, f'{given} {surname}'.strip(), size=10)
    _text(p, 237, 337, 563, 363, ' | '.join(x for x in (_date(record.get('birth_date')),
        _value(record, 'birth_place')) if x), size=9.4)
    home = '\n'.join(filter(None, (
        _value(record, 'residential_street'),
        ' '.join(filter(None, (_value(record, 'residential_postal_code'), _value(record, 'residential_city')))),
        _value(record, 'residential_country'),
    )))
    _text(p, 237, 373, 563, 459, home, size=9.4)
    housing = '\n'.join(filter(None, (
        _value(record, 'nl_housing_street'),
        ' '.join(filter(None, (_value(record, 'nl_housing_postal_code'), _value(record, 'nl_housing_city')))),
    )))
    _text(p, 237, 473, 564, 568, housing, size=9.4)
    _check(p, 242, 590, _value(record, 'nl_registered') == 'no', size=21)
    for key, y in (('bsn', 628), ('phone', 648), ('email', 668), ('iban', 691)):
        _text(p, 236, y, 560, y + (32 if key == 'iban' else 18), _value(record, key), size=9.1)

    p = doc[1]
    _text(p, 238, 89, 552, 114, ' / '.join(filter(None, (_value(record, 'bank_name'),
        _value(record, 'bank_swift')))), size=9)
    for key, x in (('doc_id_copy', 239), ('doc_medical', 290), ('doc_lb', 369), ('doc_vca', 456)):
        _check(p, x, 121, _value(record, key) == 'yes', size=10)
    _text(p, 238, 136, 553, 149, _value(record, 'required_documents_notes'), size=7.3)
    legal = _value(record, 'end_client_name')
    kvk = _value(record, 'end_client_kvk')
    btw = _value(record, 'end_client_btw')
    _text(p, 250, 281, 552, 317, '\n'.join([legal, ' | '.join(filter(None,
        (f'KVK: {kvk}' if kvk else '', f'BTW: {btw}' if btw else '')))]), size=8.5)
    _text(p, 250, 319, 552, 345, _value(record, 'work_address'), size=9)
    _text(p, 250, 349, 552, 376, ', '.join(filter(None, (' '.join(filter(None, (_value(record,
        'work_postal_code'), _value(record, 'work_city')))), _value(record, 'work_country')))), size=8.8)
    _text(p, 250, 380, 552, 417, '\n'.join(filter(None, (_value(record, 'client_contact_name'),
        _value(record, 'client_contact_email'), _value(record, 'client_contact_phone')))), size=8.1)
    _text(p, 250, 420, 555, 445, _date(record.get('start_date')), size=9)
    _text(p, 250, 449, 555, 474, _date(record.get('end_date')), size=9)
    _text(p, 286, 481, 404, 502, _value(record, 'workday_from'), size=8.8)
    _text(p, 446, 481, 558, 502, _value(record, 'workday_to'), size=8.8)
    _text(p, 285, 510, 402, 534, _value(record, 'worktime_start')[:5], size=8.8)
    _text(p, 446, 510, 525, 534, _value(record, 'worktime_end')[:5], size=8.8)
    _text(p, 285, 540, 401, 563, _number(record.get('hours_week')), size=9)
    _text(p, 250, 568, 552, 605, _value(record, 'cla'), size=9)
    _text(p, 250, 611, 552, 633, _value(record, 'position'), size=9)
    _text(p, 250, 637, 552, 664, _value(record, 'salary_group'), size=9)
    _choice(p, 'assignment_experience', record, (276, 675), (339, 675))
    _text(p, 473, 692, 510, 709, _number(record.get('experience_months_12')), size=8)
    basis = _value(record, 'remuneration_basis')
    if basis and basis != 'Directive 96/71/EC European Parliament and of the Council':
        _text(p, 250, 726, 550, 742, basis, size=7.0)

    p = doc[2]
    _text(p, 265, 85, 315, 103, _number(record.get('gross_hourly_salary')), size=8)
    _choice(p, 'time_reduction', record, (266, 129), (308, 129))
    _text(p, 266, 146, 315, 165, _number(record.get('time_reduction_percent')), size=8)
    period = _value(record, 'payment_period')
    for name, x in (('week', 306), ('4weeks', 382), ('month', 471)):
        _circle(p, x, 187, period == name)
    for key, y, no_x, yes_x in (
        ('overtime_allowance', 217, 267, 306),
        ('irregular_allowance', 247, 267, 305),
        ('shift_allowance', 275, 267, 305),
        ('bad_conditions_allowance', 312, 269, 305),
        ('one_off_payment', 342, 269, 305),
        ('year_end_bonus', 365, 268, 304),
        ('travel_costs', 393, 269, 304),
        ('travel_time', 423, 268, 304),
    ):
        _choice(p, key, record, (no_x, y), (yes_x, y))
    _text(p, 348, 384, 380, 400, _number(record.get('travel_cost_amount')), size=7.1)
    _text(p, 348, 414, 380, 431, _number(record.get('travel_time_amount')), size=7.1)
    for key, cy in (('travel_cost_unit', 393), ('travel_time_unit', 423)):
        unit = _value(record, key)
        _circle(p, 423, cy, unit == 'kilometer')
        _circle(p, 513, cy, unit == 'day')
    _text(p, 344, 449, 423, 470, _value(record, 'other_fee_1'), size=8)
    _text(p, 344, 480, 423, 499, _value(record, 'other_fee_2'), size=8)
    _text(p, 492, 449, 544, 468, _number(record.get('other_fee_1_amount')), size=8)
    _text(p, 491, 478, 545, 499, _number(record.get('other_fee_2_amount')), size=8)

    p = doc[3]
    _text(p, 254, 212, 402, 232, _date(record.get('date_of_issue')), size=9.4)
    net_amount = _number(record.get('net_hourly_salary'))
    if net_amount:
        _text(p, 42, 236, 250, 254, 'Actual net pay per hour (€)', size=8.5)
        _text(p, 254, 236, 402, 254, f'€ {net_amount}', size=9)
    _append_notes(doc, record)
    data = doc.tobytes(garbage=4, deflate=True)
    doc.close()
    return data