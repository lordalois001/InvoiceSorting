# InvoiceSorting

Fetches invoices from a mailbox automatically, renames them to `YYYY-MM-DD_Company.pdf` and files
them under `Rechnungen/year/month/`.

## Example

```
Mail attachment                      Filed as
scan_0042.pdf  (scanned)         ->  Rechnungen/2026/12/2026-12-03_Acme.pdf
photo.pdf      (phone photo)     ->  Rechnungen/2026/11/2026-11-18_Globex.pdf
draft.pdf      (no date on it)   ->  Rechnungen/_pruefen/ohne-datum_Initech.pdf
```

Folder names are German: `Rechnungen` = invoices, `_pruefen` = to review, `ohne-datum` = no date.

## Features
- New mails are processed immediately (IMAP IDLE)
- Date and company are read from the PDF, including scanned or photographed ones (OCR)
- Spam check before the PDF is opened
- Anything uncertain goes to `Rechnungen/_pruefen/` instead of being guessed
- The mailbox is only read

## Requirements
- Python 3.10+
- macOS for the background service (the script itself uses `fcntl`, so macOS or Linux)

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
These also need `reportlab`:

```bash
python3 -m unittest -v
```

## Limitations
Recognition, company name and spam check are heuristics for German and English invoices and do not
guarantee spam protection. Please check the results.

## License
MIT, see [LICENSE](LICENSE).
