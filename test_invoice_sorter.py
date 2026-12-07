"""Tests with made-up mails and PDFs. Run: python3 -m unittest -v (needs reportlab)."""

import contextlib
import datetime as dt
import io
import shutil
import subprocess
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

import invoice_sorter as s


def pdf(*lines):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, invariant=1)
    for i, line in enumerate(lines):
        c.drawString(50, 800 - 20 * i, line)
    c.save()
    return buf.getvalue()


def image_pdf(*lines):
    """PDF whose text only exists as an image (like a scan)."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "a.pdf").write_bytes(pdf(*lines))
        subprocess.run(["pdftoppm", "-r", "200", "-png", "-singlefile", f"{d}/a.pdf", f"{d}/a"], check=True)
        buf = io.BytesIO()
        c = canvas.Canvas(buf, invariant=1)
        c.drawImage(ImageReader(f"{d}/a.png"), 0, 0, *c._pagesize)
        c.save()
        return buf.getvalue()


def photo(lines, fmt="JPEG", rotate=0):
    """A page as a JPG or PNG image, optionally turned sideways."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "a.pdf").write_bytes(pdf(*lines))
        subprocess.run(["pdftoppm", "-r", "200", "-png", "-singlefile", f"{d}/a.pdf", f"{d}/a"], check=True)
        buf = io.BytesIO()
        Image.open(f"{d}/a.png").convert("RGB").rotate(rotate, expand=True).save(buf, fmt)
        return buf.getvalue()


def mail(sender, subject, attachment=None, body="Hallo", headers=()):
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"] = sender, subject, "Mon, 16 Mar 2026 10:00:00 +0100"
    for key, value in headers:
        m[key] = value
    m.set_content(body)
    if attachment:
        maintype, subtype, ext = ("application", "pdf", "pdf") if attachment.startswith(b"%PDF") \
            else ("image", s.image_type(attachment), s.image_type(attachment))
        m.add_attachment(attachment, maintype=maintype, subtype=subtype, filename=f"../../x.{ext}")
    return m.as_bytes()


INVOICE = ("Hetzner Online GmbH", "Rechnung", "Rechnungsnummer: R001",
           "Rechnungsdatum: 28.02.2026", "Gesamtbetrag 12,50 EUR")
SENDER = "Hetzner <billing@hetzner.com>"


class SorterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = s.Store(self.root)

    def files(self, *extensions):
        return sorted(str(p.relative_to(self.root)) for ext in extensions or ["pdf"]
                      for p in self.root.rglob(f"*.{ext}"))

    def test_invoice_filed_by_invoice_date(self):
        s.process_mail(mail(SENDER, "Ihre Rechnung", pdf(*INVOICE)), self.store)
        self.assertEqual(self.files(), ["2026/02/2026-02-28_Hetzner-Online.pdf"])

    def test_duplicate_skipped_and_same_name_not_overwritten(self):
        for data in (pdf(*INVOICE), pdf(*INVOICE), pdf(*INVOICE, "Position 2")):
            s.process_mail(mail(SENDER, "Rechnung", data), self.store)
        self.assertEqual(self.files(), ["2026/02/2026-02-28_Hetzner-Online.pdf",
                                        "2026/02/2026-02-28_Hetzner-Online_2.pdf"])

    def test_offer_and_unrelated_pdf_ignored(self):
        for lines in (("Angebot", "Muster GmbH", "Summe 10,00 EUR"), ("Speisekarte", "Pizza 9,00 EUR")):
            s.process_mail(mail(SENDER, "Info", pdf(*lines)), self.store)
        self.assertEqual(self.files(), [])

    def test_missing_date_goes_to_review(self):
        lines = [l for l in INVOICE if not l.startswith("Rechnungsdatum")]
        s.process_mail(mail(SENDER, "Rechnung", pdf(*lines)), self.store)
        self.assertEqual(self.files(), ["_pruefen/ohne-datum_Hetzner-Online.pdf"])

    def test_issuer_beats_recipient_company(self):
        data = pdf("Rechnung an:", "Kunde Beispiel GmbH", *INVOICE)
        s.process_mail(mail(SENDER, "Rechnung", data), self.store)
        self.assertEqual(self.files(), ["2026/02/2026-02-28_Hetzner-Online.pdf"])

    def test_without_pdf_listed(self):
        s.process_mail(mail(SENDER, "Ihre Rechnung ist online"), self.store)
        self.assertIn("no PDF", (self.root / "_pruefen/liste.md").read_text())

    def test_advert_mentioning_invoice_not_listed(self):
        s.process_mail(mail(SENDER, "Sale", body="Jetzt Kauf auf Rechnung!"), self.store)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_dry_run_writes_nothing(self):
        store = s.Store(self.root, dry_run=True)
        s.process_mail(mail(SENDER, "Rechnung", pdf(*INVOICE)), store)
        store.mark("x")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_image_only_pdf_is_read_by_ocr(self):
        data = image_pdf(*INVOICE)
        self.assertEqual(s.pdf_text(data).strip(), "")
        s.process_mail(mail(SENDER, "Hallo", data), self.store)
        self.assertEqual(self.files(), ["2026/02/2026-02-28_Hetzner-Online.pdf"])

    def test_name_and_date_come_from_pdf_not_mail(self):
        s.process_mail(mail("Ganz Anders <x@example.org>", "Rechnung 01.01.2020", pdf(*INVOICE)), self.store)
        self.assertEqual(self.files(), ["2026/02/2026-02-28_Hetzner-Online.pdf"])

    def test_new_year_and_month_folders_are_created(self):
        for date in ("28.02.2026", "03.11.2025", "05.01.2027"):
            lines = [l.replace("28.02.2026", date) for l in INVOICE]
            s.process_mail(mail(SENDER, "Rechnung", pdf(*lines)), self.store)
        self.assertEqual([f.rsplit("/", 1)[0] for f in self.files()], ["2025/11", "2026/02", "2027/01"])

    def test_spam_is_listed_but_not_saved(self):
        for headers in ([("X-Spam-Flag", "YES")], [("Authentication-Results", "mx; dmarc=fail")],
                        [("Reply-To", "a@evil.example"), ("X-Note", "x")]):
            body = "Sofort bezahlen, sonst Inkasso"
            s.process_mail(mail(SENDER, "Rechnung", pdf(*INVOICE), body, headers), self.store)
        self.assertEqual(self.files(), [])
        self.assertEqual((self.root / "_pruefen/liste.md").read_text().count("SPAM"), 3)

    def test_single_warning_goes_to_review(self):
        headers = [("Reply-To", "a@other.example")]
        s.process_mail(mail(SENDER, "Rechnung", pdf(*INVOICE), headers=headers), self.store)
        self.assertEqual(self.files(), ["_pruefen/2026-02-28_Hetzner-Online.pdf"])

    def test_trusted_sender_skips_spam_check_unless_forged(self):
        config = {"vertraute_absender": ["Tester@example.org"]}
        spammy = [("X-Spam-Flag", "YES")]
        s.process_mail(mail("T <tester@example.org>", "", pdf(*INVOICE), "", spammy), self.store, config)
        self.assertEqual(self.files(), ["2026/02/2026-02-28_Hetzner-Online.pdf"])
        forged = [("Authentication-Results", "mx; dmarc=fail")]
        data = pdf(*INVOICE, "Position 2")
        s.process_mail(mail("tester@example.org", "", data, "", forged), self.store, config)
        self.assertEqual(len(self.files()), 1)

    def test_idle_wakes_on_new_mail_and_times_out(self):
        class Fake:
            def __init__(self, *lines):
                self.lines, self.sent = list(lines), b""
                self.sock = type("Sock", (), {"settimeout": lambda *a: None})()

            def _new_tag(self):
                return b"A1"

            def send(self, data):
                self.sent += data

            def readline(self):
                line = self.lines.pop(0)
                if isinstance(line, Exception):
                    raise line
                return line

        conn = Fake(b"+ idling\r\n", b"* OK still here\r\n", b"* 2 EXISTS\r\n")
        self.assertTrue(s.wait_for_mail(conn))
        self.assertEqual(conn.sent, b"A1 IDLE\r\n")
        self.assertFalse(s.wait_for_mail(Fake(b"+ idling\r\n", TimeoutError())))

    def test_austrian_legal_forms(self):
        for form in ("OG", "GesmbH", "Ges.m.b.H.", "e.U.", "FlexCo", "KG"):
            text = f"Alpen Handel {form}\nUID: ATU12345678\n\n\n\nKunde Beispiel OG\nGasse 1"
            self.assertEqual(s.find_company(text), ("Alpen-Handel", True), form)

    def test_jpg_and_png_are_filed_with_their_own_extension(self):
        for fmt, number in (("JPEG", "R001"), ("PNG", "R002")):
            lines = [l.replace("R001", number) for l in INVOICE]
            s.process_mail(mail(SENDER, "Hi", photo(lines, fmt)), self.store)
        self.assertEqual(self.files("jpg", "png"), ["2026/02/2026-02-28_Hetzner-Online.jpg",
                                                    "2026/02/2026-02-28_Hetzner-Online.png"])

    def test_sideways_photo_is_read(self):
        s.process_mail(mail(SENDER, "Hi", photo(INVOICE, rotate=90)), self.store)
        self.assertEqual(self.files("jpg"), ["2026/02/2026-02-28_Hetzner-Online.jpg"])

    def test_logo_and_unrelated_photo_are_not_filed(self):
        logo = b"\x89PNG\r\n\x1a\n" + b"0" * 500
        for data in (logo, photo(["Holiday greetings from the beach"])):
            s.process_mail(mail(SENDER, "Hi", data), self.store)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_double_space_from_ocr_does_not_cut_the_name(self):
        text = "Muster Alpenblick  Technik GesmbH\nUID: ATU00000000"
        self.assertEqual(s.find_company(text), ("Muster-Alpenblick-Technik", True))

    def test_file_date_is_the_invoice_date(self):
        s.process_mail(mail(SENDER, "Rechnung", pdf(*INVOICE)), self.store)
        stamp = (self.root / self.files()[0]).stat().st_mtime
        self.assertEqual(dt.date.fromtimestamp(stamp), dt.date(2026, 2, 28))

    @unittest.skipUnless(shutil.which("sips"), "needs macOS sips to create a HEIC file")
    def test_heic_is_read_and_filed_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.jpg").write_bytes(photo(INVOICE))
            subprocess.run(["sips", "-s", "format", "heic", f"{d}/a.jpg", "--out", f"{d}/a.heic"],
                           check=True, capture_output=True)
            data = (Path(d) / "a.heic").read_bytes()
        self.assertEqual(s.image_type(data), "heic")
        s.process_mail(mail(SENDER, "Hi", data), self.store)
        self.assertEqual(self.files("heic"), ["2026/02/2026-02-28_Hetzner-Online.heic"])
        self.assertEqual((self.root / self.files("heic")[0]).read_bytes(), data)

    def test_dates(self):
        day = dt.date(2026, 3, 14)
        for raw in ("14.03.2026", "2026-03-14", "14. März 2026", "March 14, 2026", "14/03/2026"):
            self.assertEqual(s.parse_date(raw), day, raw)
        self.assertIsNone(s.parse_date("03/04/2026"))

    def test_imap_is_readonly_and_peeks(self):
        calls = []
        raw = mail(SENDER, "Rechnung", pdf(*INVOICE))

        class Fake:
            def select(self, folder, readonly=False):
                calls.append(("select", readonly))
                return "OK", [b"1"]

            def response(self, name):
                return name, [b"7"]

            def uid(self, command, *args):
                calls.append((command, args[-1]))
                return "OK", [b"1"] if command == "SEARCH" else [(b"1", raw), b")"]

        with contextlib.redirect_stdout(io.StringIO()):
            s.run(Fake(), self.store, ["INBOX"], None, {})
            s.run(Fake(), self.store, ["INBOX"], None, {})  # second run: nothing new
        self.assertEqual(calls[:3], [("select", True), ("SEARCH", "ALL"), ("FETCH", "(BODY.PEEK[])")])
        self.assertEqual(sum(c[0] == "FETCH" for c in calls), 1)
        self.assertEqual(len(self.files()), 1)


if __name__ == "__main__":
    unittest.main()
