# Fills the Health Insurance Change Form (app/templates/Coverage_Change_Review_Form.pdf) from values entered
# in the app, for Insurance changes -> Submit a form. The template is a fillable PDF: its own form fields are
# filled (nothing is drawn over the page), and the result stays fillable, so hospital staff can still
# complete or correct section 5 in any PDF viewer. Dates are written MM/DD/YYYY, as the form asks.
# Filling a form only builds the PDF; coverage_forms.save() stores it with its change.
from datetime import date
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, TextStringObject

TEMPLATE = Path(__file__).resolve().parent / 'templates/Coverage_Change_Review_Form.pdf'

# The template's text fields by section: (field name, label on the form, kind). kind 'date' is a date input.
SECTIONS = {
    '1. Patient and hospital information': [
        ('hospital', 'Hospital / facility name', 'text'), ('submitted', 'Submission date', 'date'),
        ('patient_name', 'Patient full name', 'text'), ('patient_dob', 'Date of birth', 'date'),
        ('patient_id', 'Patient ID / MRN', 'text'), ('phone', 'Phone number', 'text'), ('email', 'Email address', 'text')],
    '2. Previous insurance information': [
        ('old_insurer', 'Previous insurance company', 'text'), ('old_type', 'Previous coverage type / plan', 'text'),
        ('old_member', 'Member / policy number', 'text'), ('old_group', 'Group number (if applicable)', 'text'),
        ('old_end', 'Coverage end date (if known)', 'date')],
    '3. New insurance information': [
        ('new_insurer', 'New insurance company', 'text'), ('new_type', 'New coverage type / plan', 'text'),
        ('new_member', 'Member / policy number', 'text'), ('new_group', 'Group number (if applicable)', 'text'),
        ('new_start', 'New coverage effective date', 'date'), ('policyholder', 'Policyholder full name', 'text'),
        ('relationship', 'Relationship to patient', 'text'), ('holder_dob', 'Policyholder date of birth', 'date')],
    '4. Supporting documents and patient declaration': [
        ('signature', 'Patient / parent / guardian signature (typed)', 'text'),
        ('signer_name', 'Printed name / relationship', 'text'), ('signed_date', 'Date', 'date')],
    '5. Hospital use only - coverage verification': [
        ('staff', 'Verified / reviewed by', 'text'), ('verified_date', 'Review date', 'date'),
        ('source', 'Verification source / reference', 'text'), ('staff_notes', 'Notes / correction or follow-up needed', 'text')],
}
DOCUMENTS = {'card': 'Insurance card - front and back', 'letter': 'Coverage confirmation letter', 'other_doc': 'Other'}
# Section 5 status as on the form -> the template's export value for that radio button.
STATUS = {'Verified': '/verified', 'Correction needed': '/correction', 'Unable to verify': '/pending'}


def as_form_date(d):
    return d.strftime('%m/%d/%Y') if isinstance(d, date) else (d or '')


# The filled PDF. values: {field name: text or date}; documents: field names of the ticked boxes;
# status: a STATUS key, or None to leave section 5's status blank.
def fill(values, documents=(), status=None):
    fields = {k: as_form_date(v).strip() for k, v in values.items()}
    fields.update({k: '/Yes' if k in documents else '/Off' for k in DOCUMENTS})
    if status:
        fields['verification_status'] = STATUS[status]
    return _write(PdfWriter(clone_from=str(TEMPLATE)), fields)


STAFF = [f for f, _, _ in SECTIONS['5. Hospital use only - coverage verification']]


# A copy of an attached form with only the staff verification section (5) filled in; every other value in
# the form is kept as it is. Raises ValueError for a PDF that doesn't have the template's section 5 fields.
def verify(data, values, status):
    w = PdfWriter(clone_from=PdfReader(BytesIO(data)))
    have = set(w.get_fields() or {})
    if not set(STAFF + ['verification_status']) <= have:
        raise ValueError('This PDF has no staff verification section to fill in (it is not a fillable copy of the '
                         'Health Insurance Change Form). Open it and record the verification another way.')
    fields = {k: as_form_date(values.get(k)).strip() for k in STAFF}
    fields['verification_status'] = STATUS[status]
    return _write(w, fields)


def _write(w, fields):
    # A value too long for its box is written smaller (down to 6 pt) so it isn't cut off.
    for a in w.pages[0].get('/Annots', []):
        a = a.get_object()
        text = fields.get(a.get('/T'))
        if a.get('/FT') == '/Tx' and text:
            x0, _, x1, _ = map(float, a['/Rect'])
            size = max(6.0, min(12.0, (x1 - x0 - 6) / (0.55 * len(text))))
            a[NameObject('/DA')] = TextStringObject(f'/Helv {size:.1f} Tf 0 g')
    w.update_page_form_field_values(w.pages[0], fields, auto_regenerate=False)
    # Viewers rebuild the field appearances, so long values shrink to fit (the template's font size is auto).
    w.set_need_appearances_writer(True)
    out = BytesIO()
    w.write(out)
    return out.getvalue()


# The values in a filled form, as {field name: value} (blank fields left out).
def read(data):
    fields = PdfReader(BytesIO(data)).get_fields() or {}
    return {k: str(f.get('/V')) for k, f in fields.items() if f.get('/V') not in (None, '', '/Off')}
