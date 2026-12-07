# InvoiceSorting

Holt Rechnungen automatisch aus einem Mailpostfach, benennt sie `JJJJ-MM-TT_Firma.pdf` und legt
sie unter `Rechnungen/Jahr/Monat/` ab.

- Neue Mails werden sofort verarbeitet (IMAP IDLE)
- Datum und Firma kommen aus der PDF, auch aus eingescannten oder fotografierten (OCR)
- Spam-Check vor dem Öffnen der PDF
- Unsicheres landet in `Rechnungen/_pruefen/` statt geraten zu werden
- Das Postfach wird nur gelesen

## Voraussetzungen
- Python 3.10+
- macOS für den Hintergrunddienst (das Skript selbst nutzt `fcntl`, also macOS oder Linux)

```bash
brew install poppler tesseract tesseract-lang
```

## Einrichtung
1. IMAP beim Mailanbieter einschalten (getestet mit GMX).
2. Zugangsdaten eintragen:

```bash
cp .env.example .env
```

3. Optional eigene Einstellungen (vertraute Absender, eigene Firmennamen):

```bash
cp firmen.example.json firmen.json
```

## Benutzen
Probelauf, speichert nichts:

```bash
python3 invoice_sorter.py --dry-run --limit 50
```

Dauerbetrieb im Hintergrund einschalten (ausschalten mit `aus`):

```bash
sh autostart.sh an
```

Protokoll: `~/Library/Logs/InvoiceSorting.log`

## Tests
Brauchen zusätzlich `reportlab`:

```bash
python3 -m unittest -v
```

## Grenzen
Erkennung, Firmenname und Spam-Check sind Heuristiken für deutsch- und englischsprachige
Rechnungen und bisher nur mit Musterrechnungen erprobt. Bitte Ergebnisse kontrollieren.

## Lizenz
MIT, siehe [LICENSE](LICENSE).
