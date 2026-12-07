# InvoiceSorting

Fetches invoices from a mailbox automatically, renames them to `YYYY-MM-DD_Company` and files
them under `Rechnungen/year/month/`.

## Example

```
Mail attachment                      Filed as
scan_0042.pdf  (scanned)         ->  Rechnungen/2026/12/2026-12-03_Acme.pdf
IMG_8831.jpg   (phone photo)     ->  Rechnungen/2026/11/2026-11-18_Globex.jpg
draft.pdf      (no date on it)   ->  Rechnungen/_pruefen/ohne-datum_Initech.pdf
```

Folder names are German: `Rechnungen` = invoices, `_pruefen` = to review, `ohne-datum` = no date.

## Features
- New mails are processed immediately (IMAP IDLE)
- Accepts PDF, JPG, PNG and HEIC attachments; date and company are read from the document, also from scans and photos (OCR)
- Spam check before the attachment is opened
- Anything uncertain goes to `Rechnungen/_pruefen/` instead of being guessed
- Filed documents get the invoice date as their file date, so sorting by date in Finder works
- Duplicates are skipped and existing files are never overwritten
- The mailbox is only read

## Requirements
- Python 3.10+
- macOS for the background service (the script itself uses `fcntl`, so macOS or Linux)
- HEIC photos are converted with `sips` (built into macOS); on Linux install `heif-convert`

```bash
brew install poppler tesseract tesseract-lang
```

## Setup
1. Enable IMAP at your mail provider (tested with GMX).
2. Enter your credentials:

```bash
cp .env.example .env
```

3. Optional settings (trusted senders, your own company names):

```bash
cp firmen.example.json firmen.json
```

## Usage
Dry run, saves nothing:

```bash
python3 invoice_sorter.py --dry-run --limit 50
```

Turn on the background service (turn it off with `off`):

```bash
sh autostart.sh on
```

Log: `~/Library/Logs/InvoiceSorting.log`

## Tests
These also need `reportlab` (the HEIC test runs on macOS only):

```bash
python3 -m unittest -v
```

## Limitations
Recognition, company name and spam check are heuristics for German and English invoices and do not
guarantee spam protection. Please check the results.

- Only the first 5 pages of a PDF are read
- Only the inbox is watched; use `--folder` for a one-off run on another folder
- Bad photos (blurred, creased, poor light) may end up in `_pruefen` or be missed

## License
MIT, see [LICENSE](LICENSE).
