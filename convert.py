import csv
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone

# Aufruf: python convert.py [datei.csv] [--erzwingen]   (ohne Angabe: data.csv im aktuellen Ordner)
# NEU: --erzwingen uebernimmt die Liste auch dann, wenn sie stark geschrumpft ist (siehe MAX_SCHWUND)
ERZWINGEN = '--erzwingen' in sys.argv[1:]
ARGS = [a for a in sys.argv[1:] if a != '--erzwingen']
INPUT_FILE = ARGS[0] if ARGS else 'data.csv'
OUTPUT_FILE = 'filter.txt'
MIN_DOMAINS = 300        # darunter gilt die Quelle als unvollstaendig
MAX_SCHWUND = 10         # NEU: um so viel Prozent darf die Liste hoechstens schrumpfen

# plausibler Domainname: kein Leerraum, keine HTML-/Code-Zeichen, kein Doppelpunkt, mindestens ein Punkt
DOMAIN_OK = re.compile(r'^[^\s<>/"\'=(){};:,\\]+\.[^\s<>/"\'=(){};:,\\]+$')
# unsichtbare Zeichen, die sich in Domains einschleichen koennen (Soft Hyphen, Zero-Width, BOM)
INVISIBLE = re.compile('[\u00ad\u200b\u200c\u200d\u2060\ufeff]')
# NEU: erlaubte Zeichen zwischen den Punkten, sonst entstehen kaputte Regeln wie ||shop|x.com^
LABEL_OK = re.compile(r'^[A-Za-z0-9_-]{1,63}$')


def fail(msg):
    print(f'FEHLER: {msg} - filter.txt bleibt unveraendert', file=sys.stderr)
    sys.exit(1)


def normalize(raw):
    """Bereinigt einen Eintrag: unsichtbare Zeichen raus, Port und Punkt am Ende
    abschneiden, www. am Anfang weglassen, Umlaute je Label als Punycode (xn--...).
    Die Schreibweise bleibt wie in der CSV; nur Labels mit Umlauten werden klein geschrieben, sonst waere
    der Punycode falsch. Gibt None zurueck, wenn der Eintrag keine plausible
    Domain ist."""
    d = INVISIBLE.sub('', raw).strip().strip('"').strip()   # NEU: erst unsichtbare Zeichen, dann Leerraum
    d = unicodedata.normalize('NFKC', d)
    d = re.sub(r':\d{1,5}$', '', d).rstrip('.')   # DNS kennt keine Ports
    # NEU: www. am Anfang weglassen. ||domain^ sperrt die Domain samt www und allen Subdomains,
    # ||www.domain^ dagegen nicht die Domain ohne www.
    if d[:4].lower() == 'www.' and '.' in d[4:]:
        d = d[4:]
    if not DOMAIN_OK.match(d):
        return None
    labels = []
    for label in d.split('.'):
        if not label:
            return None
        if not label.isascii():
            label = 'xn--' + label.lower().encode('punycode').decode('ascii')
        if not LABEL_OK.match(label):   # NEU
            return None
        labels.append(label)
    # NEU: IP-Adressen (18.130.4.87) und Daten (13.02.2023) weglassen, eine Domain endet nie nur auf Ziffern
    if labels[-1].isdigit():
        return None
    return '.'.join(labels)


def read_previous(path):
    """Liest die bisherige filter.txt: Regeln, Zeitstempel und kompletten Text."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            text = f.read()
    except FileNotFoundError:
        return None, None, None
    lines = text.splitlines()
    rules = [l for l in lines if l.startswith('||')]
    stamp = next((l.split(': ', 1)[1] for l in lines if l.startswith('! Generated:')), None)
    return rules, stamp, text


# 0) Eingabedatei vorhanden?
if not os.path.isfile(INPUT_FILE):
    fail(f"'{INPUT_FILE}' nicht gefunden (CSV im Browser speichern und als data.csv hier ablegen oder den Pfad als Argument angeben)")

# 1) Ist die Eingabe ueberhaupt eine CSV? (HTML = Fehler-/Sperrseite)
with open(INPUT_FILE, 'r', encoding='utf-8-sig', errors='replace') as f:
    if f.read(512).lstrip().startswith('<'):
        fail(f"'{INPUT_FILE}' ist HTML (vermutlich Sperrseite von Cloudflare), keine CSV")

# 2) Domains einlesen und bereinigen: pro CSV-Zeile genau eine Regel. Auch Duplikate bleiben
#    erhalten, damit sich die Zeilenzahl mit der CSV vergleichen laesst. Nur Zeilen, die
#    keine Domain sind, werden uebersprungen.
rules = []
skipped = []             # NEU: uebersprungene Zeilen fuer das Protokoll
total = 0
try:
    with open(INPUT_FILE, 'r', encoding='utf-8-sig', newline='') as infile:
        for row in csv.reader(infile, delimiter=';'):
            if not row:
                continue
            total += 1
            domain = normalize(row[0])
            if domain:
                rules.append(f'||{domain}^')
            else:
                skipped.append(repr(row[0][:60]))
except (UnicodeDecodeError, csv.Error) as err:   # NEU: klare Meldung statt Absturz
    fail(f"'{INPUT_FILE}' ist keine lesbare UTF-8-CSV ({err})")

# 3) Plausibilitaet: lieber nichts aendern als eine kaputte Liste veroeffentlichen
if len(rules) < MIN_DOMAINS:
    fail(f'nur {len(rules)} gueltige Domains gefunden (Minimum {MIN_DOMAINS})')

# NEU: viel kleiner als bisher? Dann war der Download vermutlich unvollstaendig
old_rules, old_stamp, old_text = read_previous(OUTPUT_FILE)
if old_rules and not ERZWINGEN and len(rules) * 100 < len(old_rules) * (100 - MAX_SCHWUND):
    fail(f'nur {len(rules)} Domains, bisher waren es {len(old_rules)} (mehr als {MAX_SCHWUND} % weniger, uebernehmen mit --erzwingen)')

# 4) Neuen Inhalt aufbauen; der Zeitstempel bleibt, wenn sich die Regeln nicht geaendert haben
now = datetime.now(timezone.utc).isoformat()
stamp = old_stamp if (old_rules == rules and old_stamp) else now

header = [
    '! Title: Inoffizielle Kopie - ÖIAT Watchlist Internet Filterlist',
    '! Source: https://www.watchlist-internet.at/liste-betruegerischer-shops/csv/',
    '! Disclaimer: Inoffizielle, automatisch erzeugte Kopie. Keine Verbindung zu ÖIAT Watchlist Internet. Keine Gewaehr fuer Richtigkeit und Vollstaendigkeit.',
    f'! Generated: {stamp}',
]
content = ''.join(line + '\n' for line in header + rules)

# NEU: uebersprungene Zeilen nennen, hoechstens zehn
skip_info = f"Uebersprungen, keine Domain ({len(skipped)}): {', '.join(skipped[:10])}{' ...' if len(skipped) > 10 else ''}"

# 5) Nur schreiben, wenn sich wirklich etwas geaendert hat
if content == old_text:
    print(f'Keine Aenderungen ({len(rules)} Domains aus {total} Zeilen) - filter.txt wird nicht neu geschrieben')
    if skipped:
        print(skip_info)
    sys.exit(0)

with open(OUTPUT_FILE, 'w', encoding='utf-8', newline='\n') as outfile:   # LF wie auf dem Runner
    outfile.write(content)

print(f'{len(rules)} Domains geschrieben (aus {total} Zeilen)')
if skipped:
    print(skip_info)
utc = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
print(f'Commit-Nachricht: Update filter ({utc}) {len(rules)} Domains')
