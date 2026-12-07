#!/usr/bin/env python3
"""Fetch invoices from an IMAP mailbox and file them by year and month.

The mailbox is only read. Mail and PDF contents are treated purely as data.
Date and company come from the PDF only; the mail is used for the spam check.
Needs the standard library, `pdftotext`/`pdftoppm` (poppler) and `tesseract` (OCR).
"""

import argparse
import datetime as dt
import email
import fcntl
import hashlib
import imaplib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import unicodedata
from email import policy
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent

MONTHS = {
    "januar": 1, "january": 1, "jan": 1, "jänner": 1, "februar": 2, "february": 2, "feb": 2,
    "märz": 3, "march": 3, "mär": 3, "mar": 3, "april": 4, "apr": 4, "mai": 5, "may": 5,
    "juni": 6, "june": 6, "jun": 6, "juli": 7, "july": 7, "jul": 7, "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9, "oktober": 10, "october": 10, "okt": 10, "oct": 10,
    "november": 11, "nov": 11, "dezember": 12, "december": 12, "dez": 12, "dec": 12,
}
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
DATE = (rf"(\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}[./]\d{{1,2}}[./]\d{{2,4}}|"
        rf"\d{{1,2}}\.?\s+(?:{_MONTH})\.?\s+\d{{4}}|(?:{_MONTH})\.?\s+\d{{1,2}},?\s+\d{{4}})")

# order = priority
DATE_LABELS = [
    r"rechnungs-?\s?datum", r"invoice\s+date", r"date\s+of\s+issue", r"belegdatum",
    r"ausstellungsdatum", r"(?<![a-zäöü-])datum", r"(?<![a-z] )(?<![a-z-])date",
]

INVOICE_WORD = re.compile(r"rechnung|invoice|quittung|\breceipt\b", re.I)
NUMBER_LABEL = re.compile(
    r"rechnungs?-?\s?(nummer|nr)|invoice\s*(number|no\b|#)|beleg-?\s?(nummer|nr)|"
    r"receipt\s*(number|#)|rechnungsdatum|invoice\s+date", re.I)
AMOUNT = re.compile(
    r"(€|\bEUR\b|\$|\bUSD\b|\bCHF\b|£)\s?\d[\d.,' ]*|\d[\d.,']*[.,]\d{2}\s?(€|EUR\b|USD\b|CHF\b|£)")
# headings of documents that are not invoices
NOT_INVOICE = re.compile(
    r"^\s*(angebot|kostenvoranschlag|mahnung|zahlungserinnerung|auftragsbestätigung|"
    r"bestellbestätigung|lieferschein|quotation|quote|payment reminder|order confirmation|"
    r"delivery note)\b", re.I | re.M)

LEGAL_FORM = (r"(?:GmbH\s*&\s*Co\.?\s*KG|GmbH|Ges\.?\s?m\.?\s?b\.?\s?H\.?|mbH|FlexCo|AG|UG(?:\s*\(haftungsbeschränkt\))?|KG|OHG|OG|SE|"
              r"e\.\s?U\.|e\.\s?K\.|e\.\s?V\.|Ltd\.?|Limited|Inc\.?|LLC|B\.V\.|S\.à\s?r\.l\.|SARL|S\.A\.)")
COMPANY = re.compile(rf"([A-ZÄÖÜ0-9][\wÄÖÜäöüß&.+'-]*(?:[ ][\wÄÖÜäöüß&.+'-]+){{0,4}}?),?[ ]+{LEGAL_FORM}(?![\w])")

# in the mail body the bare word is not enough (adverts say "Kauf auf Rechnung")
BODY_HINT = re.compile(r"(ihre|deine)\s+(\w+\s+)?(rechnung|quittung)\b|your\s+(\w+\s+)?(invoice|receipt)\b", re.I)

FREEMAIL = {"gmx", "web", "gmail", "googlemail", "outlook", "hotmail", "yahoo", "icloud",
            "t-online", "freenet", "aol", "live", "me", "proton", "protonmail", "posteo"}


# ---------------------------------------------------------------- Analysis

def parse_date(raw):
    """Parse a date. Returns None if invalid or ambiguous."""
    s = raw.strip().lower()
    try:
        if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s):
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.fullmatch(r"(\d{1,2})([./])(\d{1,2})[./](\d{2}|\d{4})", s):
            a, b, year = int(m[1]), int(m[3]), int(m[4])
            year += 2000 if year < 100 else 0
            if m[2] == "/":
                if a <= 12 and b <= 12 and a != b:
                    return None  # 03/04/2026: day/month or month/day?
                if b > 12:
                    a, b = b, a
            return dt.date(year, b, a)
        if m := re.fullmatch(rf"(\d{{1,2}})\.?\s+({_MONTH})\.?\s+(\d{{4}})", s):
            return dt.date(int(m[3]), MONTHS[m[2]], int(m[1]))
        if m := re.fullmatch(rf"({_MONTH})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})", s):
            return dt.date(int(m[3]), MONTHS[m[1]], int(m[2]))
    except ValueError:
        return None
    return None


def find_invoice_date(text):
    for label in DATE_LABELS:
        # right after the label or (in tables) on the next line
        m = re.search(rf"{label}[ \t]*:?[ \t]*{DATE}", text, re.I) \
            or re.search(rf"{label}[ \t]*:?[^\n]*\n[ \t]*{DATE}", text, re.I)
        if m:
            return parse_date(m[m.lastindex])
    return None


def classify(text):
    """'yes', 'unsure' or 'no'."""
    word = bool(INVOICE_WORD.search(text))
    number = bool(NUMBER_LABEL.search(text))
    amount = bool(AMOUNT.search(text))
    head = "\n".join([l for l in text.splitlines() if l.strip()][:15])
    if NOT_INVOICE.search(head):
        return "unsure" if number else "no"
    if word and number and amount:
        return "yes"
    if word and (number or amount):
        return "unsure"
    return "no"


def clean_name(name):
    name = unicodedata.normalize("NFC", name)
    name = re.sub(rf"[ ,]+{LEGAL_FORM}\s*$", "", name.strip())
    name = re.sub(r"[^\w]+", "-", name).replace("_", "-")
    return re.sub(r"-{2,}", "-", name).strip("-")[:60]


def _flat(s):
    s = s.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return re.sub(r"[^a-z0-9]", "", s)


# details that usually appear next to the issuer (footer)
ISSUER_MARK = re.compile(r"\bHR[AB]\b|Amtsgericht|Geschäftsführ|USt\.?-?\s?Id|Steuer-?\s?(nummer|nr)|"
                         r"\bUID\b|\bATU\d|\bFN\s?\d|Firmenbuch|\bIBAN\b|VAT\s*(ID|No|Reg)|Registered", re.I)
# a line with this label and the one after it belong to the recipient
RECIPIENT_MARK = re.compile(r"^\s*(rechnung\s+an|rechnungsempfänger|rechnungsadresse|empfänger|"
                            r"kunde\s*:|an\s*:|bill(ed)?\s+to|sold\s+to|ship\s+to)", re.I)
DOMAIN = re.compile(r"(?:www\.|[\w.+-]+@)((?:[a-z0-9-]+\.)+[a-z]{2,})", re.I)


def find_company(text, config=None):
    """(company name, certain?) taken from the PDF text only."""
    config = config or {}
    for needle, name in config.get("aliase", {}).items():
        if needle.lower() in text.lower():
            return clean_name(name), True
    own = [_flat(n) for n in config.get("eigene_namen", []) if _flat(n)]
    domains = []
    for m in DOMAIN.finditer(text):
        parts = m[1].lower().split(".")
        if parts[-2] not in FREEMAIL and parts[-2] not in domains:
            domains.append(parts[-2])

    lines = text.splitlines()  # keep blank lines, they separate issuer and recipient
    top = [i for i, line in enumerate(lines) if line.strip()][:3]
    scores, skip = {}, 0
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        if RECIPIENT_MARK.search(line):
            skip = 2
        recipient, skip = skip > 0, max(0, skip - 1)
        # OCR often puts two spaces between words; three or more separate columns
        for column in re.split(r"\s{3,}|[|•·]", re.sub(r"(?<=\S)  (?=\S)", " ", line)):
            m = COMPANY.search(column)
            if not m or recipient:
                continue
            name = clean_name(m[1])
            if not name or any(o in _flat(name) for o in own):
                continue
            score = scores.get(name)
            if score is None:
                first = _flat(name.split("-")[0])
                score = 2 if any(len(first) > 2 and first in _flat(d) for d in domains) else 0
                score += 1 if i in top else 0
            else:
                score += 1
            if ISSUER_MARK.search(" ".join(lines[max(0, i - 1):i + 2])):
                score += 3
            scores[name] = score

    if scores:
        ranked = sorted(scores, key=scores.get, reverse=True)
        sure = len(ranked) == 1 or scores[ranked[0]] - scores[ranked[1]] >= 2
        return ranked[0], sure
    if domains:
        return clean_name(domains[0].capitalize()), len(domains) == 1
    return "Unknown", False


def _tool(args, timeout):
    try:
        out = subprocess.run(args, capture_output=True, timeout=timeout, check=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return ""
    return unicodedata.normalize("NFC", out.stdout.decode("utf-8", "replace"))


def pdf_text(data):
    """Text embedded in the PDF."""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
        tmp.write(data)
        tmp.flush()
        return _tool(["pdftotext", "-layout", "-l", "5", tmp.name, "-"], 60)


def pdf_ocr(data):
    """OCR on the rendered pages, for text that only exists as an image."""
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "in.pdf"
        source.write_bytes(data)
        _tool(["pdftoppm", "-r", "300", "-gray", "-png", "-l", "5", "-scale-to", "3600",
               str(source), str(Path(folder) / "page")], 120)
        return "\n".join(_tool(["tesseract", str(page), "stdout", "-l", "deu+eng", "--psm", "4",
                                "-c", "preserve_interword_spaces=1"], 120)
                         for page in sorted(Path(folder).glob("page*.png")))


# first bytes of the supported image formats
IMAGE_TYPES = {b"\xff\xd8\xff": "jpg", b"\x89PNG\r\n\x1a\n": "png"}
MIN_IMAGE_BYTES = 15_000  # smaller images are logos and signature icons


HEIC_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"mif1"}  # iPhone photos


def image_type(data):
    if data[4:8] == b"ftyp" and data[8:12] in HEIC_BRANDS:
        return "heic"
    return next((ext for magic, ext in IMAGE_TYPES.items() if data.startswith(magic)), None)


def heic_to_jpg(data):
    """tesseract cannot read HEIC: convert a temporary copy (the original is what gets filed)."""
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder) / "in.heic", Path(folder) / "out.jpg"
        source.write_bytes(data)
        if shutil.which("sips"):  # built into macOS
            _tool(["sips", "-s", "format", "jpeg", str(source), "--out", str(target)], 60)
        elif shutil.which("heif-convert"):
            _tool(["heif-convert", str(source), str(target)], 60)
        return target.read_bytes() if target.exists() else b""


def image_ocr(data, ext, psm):
    with tempfile.NamedTemporaryFile(suffix=f".{ext}") as tmp:
        tmp.write(data)
        tmp.flush()
        return _tool(["tesseract", tmp.name, "stdout", "-l", "deu+eng", "--psm", str(psm),
                      "-c", "preserve_interword_spaces=1"], 120)


def read_image(data, ext, config=None):
    """OCR a photo; if that is not enough, retry with orientation detection (rotated photos)."""
    if ext == "heic":
        data, ext = heic_to_jpg(data), "jpg"
        if not data:
            return analyze("", config)
    best = analyze(image_ocr(data, ext, 4), config)
    if _quality(best) < (2, 2):
        turned = analyze(image_ocr(data, ext, 1), config)
        if not best["text"].strip() or _quality(turned) > _quality(best):
            best = turned
    return best


def analyze(text, config=None):
    date = find_invoice_date(text)
    if date and not 2000 <= date.year <= dt.date.today().year + 1:
        date = None
    company, sure = find_company(text, config)
    return {"text": text, "verdict": classify(text), "date": date, "company": company, "sure": sure}


def _quality(result):
    return ({"yes": 2, "unsure": 1, "no": 0}[result["verdict"]],
            bool(result["date"]) + result["sure"])


def read_pdf(data, config=None):
    """Embedded text first; run OCR too if that does not yield every detail."""
    text = pdf_text(data)
    best = analyze(text, config)
    if _quality(best) < (2, 2):
        scanned = pdf_ocr(data)
        if scanned.strip():
            for candidate in (analyze(scanned, config), analyze(text + "\n" + scanned, config)):
                if not best["text"].strip() or _quality(candidate) > _quality(best):
                    best = candidate
    return best


# ---------------------------------------------------------------- Filing

def set_file_date(path, date):
    """Date the file like the invoice, so file managers can sort by date too.

    macOS also moves the creation date back when the modification date is set earlier.
    """
    stamp = dt.datetime.combine(date, dt.time(12)).timestamp()
    os.utime(path, (stamp, stamp))


class Store:
    def __init__(self, root, dry_run=False):
        self.root = Path(root)
        self.dry_run = dry_run
        self.state_file = self.root / ".state.json"
        self.state = {"processed": [], "hashes": {}}
        if self.state_file.exists():
            self.state = json.loads(self.state_file.read_text())

    def save(self, data, date, company, sure, ext="pdf"):
        """Target path, or None for a duplicate. Never overwrites."""
        digest = hashlib.sha256(data).hexdigest()
        if digest in self.state["hashes"]:
            return None
        folder = self.root / f"{date:%Y}" / f"{date:%m}" if sure else self.root / "_pruefen"
        stem = f"{date:%Y-%m-%d}_{company}" if date else f"ohne-datum_{company}"
        target, n = folder / f"{stem}.{ext}", 1
        while target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() == digest:
                self.state["hashes"][digest] = str(target.relative_to(self.root))
                return None
            n += 1
            target = folder / f"{stem}_{n}.{ext}"
        if not self.dry_run:
            folder.mkdir(parents=True, exist_ok=True)
            with open(target, "xb") as f:
                f.write(data)
            if date:
                set_file_date(target, date)
        self.state["hashes"][digest] = str(target.relative_to(self.root))
        return target

    def note(self, line):
        """Add an entry to the review list."""
        if self.dry_run:
            return
        path = self.root / "_pruefen" / "liste.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"- {line}\n")

    def mark(self, key):
        self.state["processed"].append(key)
        if not self.dry_run:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, indent=1))
            tmp.replace(self.state_file)


def _plain(value):
    """Mail values on one line, without Markdown characters, for the review list."""
    return re.sub(r"[\[\]()<>`*_|!#\s]+", " ", str(value or "")).strip()[:120]


DANGEROUS = (".exe", ".scr", ".js", ".vbs", ".bat", ".cmd", ".com", ".jar", ".iso", ".img",
             ".lnk", ".docm", ".xlsm", ".htm", ".html")
PRESSURE = re.compile(r"letzte (mahnung|warnung)|sofort (zahlen|bezahlen|handeln)|konto (wird )?gesperrt|"
                      r"inkasso|pfändung|verify your account|account (has been )?suspended|"
                      r"urgent payment|bitcoin|gewonnen", re.I)


def _domain(header):
    parts = parseaddr(str(header or ""))[1].rpartition("@")[2].lower().split(".")
    return ".".join(parts[-2:])


def check_spam(msg, body="", folder="INBOX", trusted=()):
    """('spam' | 'suspect' | 'ok', reasons). Looks at the mail only, never the PDF."""
    hard, soft = [], []
    # only the topmost header comes from your provider, the sender can forge further ones
    auth = str((msg.get_all("Authentication-Results") or [""])[0]).lower()
    sender = parseaddr(str(msg.get("From", "")))[1].lower()
    # trusted senders always pass, unless the address is provably forged
    if sender in {t.lower() for t in trusted} and "dmarc=fail" not in auth:
        return "ok", []
    if re.search(r"spam|junk", folder, re.I):
        hard.append("in the spam folder")
    if str(msg.get("X-Spam-Flag", "")).strip().upper().startswith("YES"):
        hard.append("marked as spam by the provider")
    gmx = str(msg.get("X-GMX-Antispam", "")).strip()
    if gmx and not gmx.startswith("0"):
        hard.append("marked by the GMX spam filter")
    if "dmarc=fail" in auth:
        hard.append("forged sender (DMARC failed)")
    elif "spf=fail" in auth or "dkim=fail" in auth:
        soft.append("sender verification failed")
    names = [(part.get_filename() or "").lower() for part in msg.walk()]
    if any(n.endswith(DANGEROUS) for n in names):
        soft.append("dangerous attachment type")
    reply = _domain(msg.get("Reply-To"))
    if reply and reply != _domain(msg.get("From")):
        soft.append("reply address differs")
    if PRESSURE.search(str(msg.get("Subject", "")) + " " + body):
        soft.append("pressure language")
    if hard or len(soft) >= 2:
        return "spam", hard + soft
    return ("suspect", soft) if soft else ("ok", [])


def process_mail(raw, store, config=None, folder="INBOX"):
    """Process one mail. Returns messages."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    subject = str(msg.get("Subject", ""))
    # only used to find the mail again from the review list
    try:
        received = f"{parsedate_to_datetime(str(msg['Date'])):%Y-%m-%d}"
    except (TypeError, ValueError):
        received = "?"
    about = f"{received} · {_plain(parseaddr(str(msg.get('From', '')))[1])} · {_plain(subject)}"

    messages, pdfs, images, body = [], [], [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        data = part.get_payload(decode=True) or b""
        name = (part.get_filename() or "").lower()
        if data.startswith(b"%PDF") or (name.endswith(".pdf") and data):
            pdfs.append(data)
        elif image_type(data):
            if len(data) >= MIN_IMAGE_BYTES:
                images.append((data, image_type(data)))
        elif part.get_content_maintype() == "text" and not name:
            charset = part.get_content_charset()
            body.append(data.decode(charset if charset and _known(charset) else "utf-8", "replace"))
    text_body = " ".join(body)
    about_invoice = bool(INVOICE_WORD.search(subject) or BODY_HINT.search(text_body))

    spam, why = check_spam(msg, text_body, folder, (config or {}).get("vertraute_absender", ()))
    if spam == "spam":
        # attachments are neither opened nor saved, the mail stays in the mailbox
        if pdfs or images or about_invoice:
            store.note(f"SPAM, not saved · {about} · {', '.join(why)}")
            messages.append(f"SPAM    {_plain(subject)} ({', '.join(why)})")
        return messages

    filed = False  # did any attachment turn out to be an invoice?
    for data, ext in [(d, "pdf") for d in pdfs] + images:
        result = read_pdf(data, config) if ext == "pdf" else read_image(data, ext, config)
        kind = "PDF" if ext == "pdf" else "image"
        reasons = [f"possible spam: {', '.join(why)}"] if spam == "suspect" else []
        unreadable = not result["text"].strip()
        if unreadable and (ext == "pdf" or about_invoice):
            reasons.append(f"{kind} not readable")
        elif unreadable or result["verdict"] == "no":
            messages.append(f"ignored: {kind} not recognised as an invoice: {_plain(subject) or '(no subject)'}")
            continue
        elif result["verdict"] == "unsure":
            reasons.append("not clearly an invoice")
        if result["date"] is None:
            reasons.append("no clear invoice date")
        if not result["sure"]:
            reasons.append("company name uncertain")

        filed = True
        target = store.save(data, result["date"], result["company"], not reasons, ext)
        if target is None:
            messages.append(f"duplicate skipped: {_plain(subject)}")
            continue
        rel = target.relative_to(store.root)
        if reasons:
            store.note(f"`{rel}` · {about} · {', '.join(reasons)}")
            messages.append(f"REVIEW  {rel} ({', '.join(reasons)})")
        else:
            messages.append(f"OK      {rel}")

    if not pdfs and not filed and about_invoice:
        store.note(f"no PDF · {about}")
        messages.append(f"REVIEW  no PDF: {_plain(subject)}")
    if not pdfs and not messages:
        messages.append(f"ignored: no PDF or image attached: {_plain(subject) or '(no subject)'}")
    return messages


def _known(charset):
    try:
        "".encode(charset or "utf-8")
        return True
    except LookupError:
        return False


# ---------------------------------------------------------------- IMAP

def load_env(path):
    if not path.exists():
        sys.exit(f"{path} is missing. Template: .env.example")
    env = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            env[key.strip()] = value
    missing = [k for k in ("IMAP_HOST", "IMAP_USER", "IMAP_PASSWORD") if not env.get(k)]
    if missing:
        sys.exit(f"Missing in .env: {', '.join(missing)}")
    return env


def connect(env):
    conn = imaplib.IMAP4_SSL(env["IMAP_HOST"], int(env.get("IMAP_PORT") or 993),
                             ssl_context=ssl.create_default_context(), timeout=60)
    user, password = env["IMAP_USER"], env["IMAP_PASSWORD"]
    try:
        if (user + password).isascii():
            conn.login(user, password)
        else:
            conn.authenticate("PLAIN", lambda _: f"\0{user}\0{password}".encode())
    except imaplib.IMAP4.error:
        sys.exit("Login rejected. Check: is IMAP enabled at your provider (GMX: e-mail settings "
                 "> POP3/IMAP)? Are address and password in .env correct?")
    return conn


def run(conn, store, folders, limit, config):
    for folder in folders:
        status, _ = conn.select(f'"{folder}"', readonly=True)  # readonly: change nothing
        if status != "OK":
            print(f"Folder not found: {folder}")
            continue
        validity = (conn.response("UIDVALIDITY")[1] or [b"0"])[0]
        validity = (validity or b"0").decode()
        _, data = conn.uid("SEARCH", None, "ALL")
        done = set(store.state["processed"])
        todo = [u for u in data[0].split() if f"{folder}:{validity}:{u.decode()}" not in done]
        if limit:
            todo = todo[-limit:]
        if todo:
            print(f"{dt.datetime.now():%Y-%m-%d %H:%M} {folder}: {len(todo)} new mails")
        for i, uid in enumerate(todo, 1):
            try:
                _, fetched = conn.uid("FETCH", uid, "(BODY.PEEK[])")  # PEEK: stays unread
                raw = next(item[1] for item in fetched if isinstance(item, tuple))
                for message in process_mail(raw, store, config, folder):
                    print(f"  {message}")
                store.mark(f"{folder}:{validity}:{uid.decode()}")
            except (imaplib.IMAP4.abort, OSError):
                raise
            except Exception as error:  # one broken mail does not stop the run
                print(f"  ERROR in mail {uid.decode()}: {type(error).__name__}: {error}")
            if i % 50 == 0:
                print(f"  … {i}/{len(todo)}")


def check(conn, folders, limit=None, dry_run=False):
    """One pass. Returns False if another pass is already running."""
    with open(BASE / ".lock", "w") as lock:  # background and manual runs never overlap
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        # optional: {"vertraute_absender": ["a@b.de"], "eigene_namen": ["My Company"],
        #            "aliase": {"domain.com": "Company Name"}}
        config_file = BASE / "firmen.json"
        config = json.loads(config_file.read_text()) if config_file.exists() else {}
        run(conn, Store(BASE / "Rechnungen", dry_run), folders, limit, config)
    return True


def wait_for_mail(conn, seconds=300):
    """IMAP IDLE: block until the server reports a new mail (True) or the time is up."""
    tag = conn._new_tag()
    conn.send(tag + b" IDLE\r\n")
    if not conn.readline().startswith(b"+"):
        raise imaplib.IMAP4.abort("server rejected IDLE")
    conn.sock.settimeout(seconds)
    try:
        while line := conn.readline():
            if line.rstrip().endswith(b"EXISTS"):
                return True
        raise imaplib.IMAP4.abort("connection closed")
    except TimeoutError:
        return False


def watch(env, folder):
    """Run forever: check, wait for a notification, reconnect."""
    while True:
        conn = None
        try:
            conn = connect(env)
            check(conn, [folder])
            check(conn, [folder])  # anything that arrived during the first pass
            wait_for_mail(conn)
        except (imaplib.IMAP4.error, OSError) as error:
            print(f"{dt.datetime.now():%Y-%m-%d %H:%M} connection: {error}; retrying in 30 s")
            time.sleep(30)
        finally:
            if conn:
                try:
                    conn.shutdown()  # after a timeout the connection is unusable
                except OSError:
                    pass


def main():
    parser = argparse.ArgumentParser(description="Sort invoices from a mailbox")
    parser.add_argument("--dry-run", action="store_true", help="show only, save nothing")
    parser.add_argument("--limit", type=int, help="only the newest N new mails")
    parser.add_argument("--folder", action="append", help="IMAP folder (default: INBOX)")
    parser.add_argument("--watch", action="store_true", help="keep waiting for new mails")
    args = parser.parse_args()
    if args.watch and (args.dry_run or args.limit):
        parser.error("--watch cannot be combined with --dry-run or --limit")

    env = load_env(BASE / ".env")
    missing = [tool for tool in ("pdftotext", "pdftoppm", "tesseract") if not shutil.which(tool)]
    if missing:
        sys.exit(f"Missing: {', '.join(missing)} (brew install poppler tesseract tesseract-lang)")
    folders = args.folder or ["INBOX"]
    if args.watch:
        watch(env, folders[0])
    conn = connect(env)
    try:
        if not check(conn, folders, args.limit, args.dry_run):
            sys.exit("Another run is in progress, please wait a moment.")
    finally:
        conn.logout()


if __name__ == "__main__":
    main()
