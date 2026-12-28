"""
POCUS Weekly Digest — Versione con lista destinatari (da secret DESTINATARI)
Pronto Soccorso San Giovanni Bosco, Torino

Comando: python newsletter_rss.py
"""

import re
import json
import time
import html
import http.client
import logging
import base64
import os
import smtplib
import uuid
import pathlib
import tempfile
import shutil
import subprocess
import sys
import urllib.request
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from email.mime.base import MIMEBase
from email.mime.audio import MIMEAudio
from email import encoders
from zoneinfo import ZoneInfo
from datetime import datetime, timedelta, timezone, time as dt_time

import auguri_gif
import config as cfg
import controlli
import corsi as avvisi
import instagram
import telegram_podcast
from pocus_search import cerca_articoli_pubmed, potenzialmente_pocus

DESTINATARI_FISSI = [
    "francesco.panero@aslcittaditorino.it",
    "pietro.tizzani@aslcittaditorino.it",
    "jacopo.pieroni@aslcittaditorino.it",
    "marcella.converso@aslcittaditorino.it",
    "valeria.milazzo@aslcittaditorino.it",
    "manuela.valle@aslcittaditorino.it",
    "giulia.cavalot@aslcittaditorino.it",
    "marta.cravino@aslcittaditorino.it",
    "sara.delcolle@aslcittaditorino.it",
    "paolo.petitti@aslcittaditorino.it",
    "immacolata.andria@aslcittaditorino.it",
    "massimo.perotto@gmail.com",
    "elvira.fanelli@aslcittaditorino.it",
    "daniela.viscovo@aslcittaditorino.it",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(cfg.LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("newsletter_rss")


def esc(s):
    """Escape per inserire testo dinamico nell'HTML dell'email."""
    return html.escape(str(s or ""), quote=True)


def carica_destinatari():
    """Destinatari fissi + iscritti da subscribers.json.
    NB: il log riporta solo i CONTEGGI, mai gli indirizzi — il log viene
    caricato come artifact e non deve contenere dati personali."""
    fissi = list(DESTINATARI_FISSI)
    try:
        sub_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "subscribers.json")
        with open(sub_path, encoding="utf-8") as f:
            subs = json.load(f)
        emails_sub = [
            s["email"].strip().lower()
            for s in subs
            if "@" in s.get("email", "") and " " not in s.get("email", "")
        ]
        tutti = list(fissi)
        fissi_lower = {e.lower() for e in fissi}
        for e in emails_sub:
            if e not in fissi_lower:
                tutti.append(e)
        log.info(f"Destinatari: {len(tutti)} "
                 f"({len(fissi)} fissi + {len(tutti) - len(fissi)} subscribers)")
    except Exception as e:
        log.error(f"Errore carica subscribers: {e} — uso solo i destinatari fissi ({len(fissi)})")
        tutti = fissi

    # Deduplica ignorando le maiuscole, mantenendo l'ordine: senza, un indirizzo
    # presente due volte con grafie diverse riceve il digest doppio.
    visti, unici = set(), []
    for e in tutti:
        k = e.strip().lower()
        if k and k not in visti:
            visti.add(k)
            unici.append(e.strip())
    if len(unici) < len(tutti):
        log.info(f"Deduplica destinatari: {len(tutti)} voci -> {len(unici)} univoci")
    return unici



_RE_ESCLUSI = [re.compile(p, re.IGNORECASE) for p in cfg.ESCLUSIONI_TITOLO]


def escluso_per_titolo(titolo):
    """True se il titolo indica un tipo di pubblicazione da escludere."""
    # PubMed racchiude tra parentesi quadre i titoli tradotti da altre lingue.
    t = (titolo or "").strip().lstrip("[").strip()
    return any(r.search(t) for r in _RE_ESCLUSI)


# Campi ammessi negli oggetti JSON restituiti dal modello (filtro e sintesi).
# Servono al recupero per oggetto: tenerli allineati con i prompt di config.py.
_CHIAVI_JSON = ("pmid", "sintesi", "rilevanza", "limite", "tipo",
                "tema", "categoria", "perche")
_K = "|".join(_CHIAVI_JSON)
_RE_INIZIO_OGGETTO = re.compile(r'\{\s*"(?:' + _K + r')"\s*:')
_RE_CAMPO = re.compile(r'(?:^|[{,]|(?<="))\s*"(' + _K + r')"\s*:\s*')


def _ripara_oggetto(blocco):
    """Ricostruisce un oggetto JSON le cui stringhe contengono virgolette doppie
    non escapate (es. un nome di trial tra virgolette). Il confine tra un campo e
    il successivo e' la chiave nota che segue, non la virgoletta."""
    corpo = blocco.strip()[1:-1]
    campi = list(_RE_CAMPO.finditer(corpo))
    if not campi:
        return None
    ob = {}
    for k, m in enumerate(campi):
        fine = campi[k + 1].start() if k + 1 < len(campi) else len(corpo)
        valore = corpo[m.end():fine].strip().rstrip(",").rstrip()
        try:
            if len(valore) >= 2 and valore[0] == '"' and valore[-1] == '"':
                interno = re.sub(r'(?<!\\)"', r'\\"', valore[1:-1])
                ob[m.group(1)] = json.loads('"' + interno + '"', strict=False)
            else:
                ob[m.group(1)] = json.loads(valore)
        except ValueError:
            return None
    return ob


def _recupera_oggetti(t):
    """Recupero per oggetto da un array JSON non valido. Gli oggetti troncati
    (risposta tagliata da max_tokens) vengono scartati: l'articolo mancante
    verra' rifatto dal fallback singolo, gli altri si salvano."""
    inizi = [m.start() for m in _RE_INIZIO_OGGETTO.finditer(t)]
    oggetti = []
    for i, a in enumerate(inizi):
        b = inizi[i + 1] if i + 1 < len(inizi) else len(t)
        blocco = re.sub(r'[\s,\]]+$', '', t[a:b])
        if not blocco.endswith("}"):
            continue
        try:
            oggetti.append(json.loads(blocco, strict=False))
        except ValueError:
            ob = _ripara_oggetto(blocco)
            if ob:
                oggetti.append(ob)
    return oggetti


def _estrai_json_array(testo):
    """Estrae il primo array JSON dalla risposta, tollerando i fence markdown.
    Se il JSON non e' valido (tipicamente virgolette doppie non escapate in un
    testo) non scarta l'intera risposta: logga il punto d'errore e recupera gli
    oggetti uno per uno, cosi' il fallback singolo scatta solo per quelli davvero
    irrecuperabili invece che per tutti."""
    t = re.sub(r"^```(?:json)?\s*", "", testo.strip())
    t = re.sub(r"\s*```$", "", t)
    inizio, fine = t.find("["), t.rfind("]")
    if inizio == -1:
        raise ValueError(f"Nessun array JSON nella risposta: {t[:200]}")
    candidato = t[inizio:fine + 1] if fine > inizio else t[inizio:]
    try:
        return json.loads(candidato)
    except json.JSONDecodeError as e:
        a = max(0, e.pos - 150)
        log.warning(
            f"JSON non valido ({e.msg}, posizione {e.pos} di {len(candidato)}): "
            f"...{candidato[a:e.pos + 150]!r}..."
        )
        recuperati = _recupera_oggetti(t[inizio:])
        if not recuperati:
            raise
        log.warning(f"    recuperati {len(recuperati)} oggetti dalla risposta non valida")
        return recuperati


def numero_settimana():
    now = datetime.now()
    mesi = ["Gennaio","Febbraio","Marzo","Aprile","Maggio","Giugno",
            "Luglio","Agosto","Settembre","Ottobre","Novembre","Dicembre"]
    return {
        "settimana": now.isocalendar()[1],
        "anno":      now.year,
        "giorno":    now.day,
        "mese":      mesi[now.month - 1],
    }


def fetch_url(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": cfg.NCBI_TOOL})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception as e:
            log.warning(f"Tentativo {attempt+1}/3 fallito: {e}")
            time.sleep(2 ** attempt)
    raise RuntimeError(f"Fetch fallito: {url}")


NS = {"dc": "http://purl.org/dc/elements/1.1/"}


def url_rss_pubmed(issn, limit=None):
    n = limit or cfg.RSS_LIMIT_DEFAULT
    return f"https://pubmed.ncbi.nlm.nih.gov/rss/journals/{issn}/?limit={n}&utm_campaign=journals"


def parse_pubdate(s):
    if not s:
        return None
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(s)
    except Exception:
        return None


def estrai_abstract_da_description(desc):
    if not desc:
        return ""
    testo = re.sub(r"<[^>]+>", " ", desc)
    testo = html.unescape(testo)
    testo = re.sub(r"PMID:\s*\d+.*$", "", testo, flags=re.IGNORECASE)
    testo = re.sub(r"DOI:\s*[\w./-]+", "", testo, flags=re.IGNORECASE)
    testo = re.sub(r"\s+", " ", testo).strip()
    return testo[:2500]


def estrai_pmid(item):
    link_el = item.find("link")
    if link_el is not None and link_el.text:
        m = re.search(r"/(\d{7,9})/?", link_el.text)
        if m:
            return m.group(1)
    for ident in item.findall("dc:identifier", NS):
        if ident.text and ident.text.startswith("pmid:"):
            return ident.text.replace("pmid:", "").strip()
    return ""


def estrai_doi(item):
    for ident in item.findall("dc:identifier", NS):
        if ident.text and ident.text.startswith("doi:"):
            return ident.text.replace("doi:", "").strip()
    return ""


def estrai_autori(item):
    creators = item.findall("dc:creator", NS)
    nomi = [c.text for c in creators if c.text]
    if not nomi:
        return ""
    if len(nomi) > 3:
        return ", ".join(nomi[:3]) + " et al."
    return ", ".join(nomi)


def _leggi_feed(url):
    """Scarica e analizza un feed RSS. Restituisce la radice XML."""
    return ET.fromstring(fetch_url(url))


def fetch_feed(rivista):
    url = url_rss_pubmed(rivista["issn"], rivista.get("limit"))
    try:
        root = _leggi_feed(url)
    except Exception as e:
        log.error(f"  {rivista['nlmta']}: errore RSS {e}")
        return []

    # Un feed senza <item> arriva come HTTP 200 con XML valido: fetch_url non
    # solleva nulla e non ritenta. Ma PubMed a volte restituisce feed vuoti in
    # modo transitorio (il 26/08/2026 quattro riviste consolidate insieme), per
    # cui vale un secondo tentativo prima di darla per persa.
    if not root.findall(".//item"):
        time.sleep(3)
        try:
            root = _leggi_feed(url)
            if root.findall(".//item"):
                log.info(f"  {rivista['nlmta']}: feed vuoto al primo tentativo, "
                         "recuperato al secondo")
        except Exception as e:
            log.warning(f"  {rivista['nlmta']}: secondo tentativo fallito ({e})")

    articoli = []
    for item in root.findall(".//item"):
        titolo   = (item.findtext("title") or "").strip()
        link     = (item.findtext("link") or "").strip()
        desc     = item.findtext("description") or ""
        pubdate  = parse_pubdate(item.findtext("pubDate"))
        pmid     = estrai_pmid(item)
        doi      = estrai_doi(item)
        autori   = estrai_autori(item)
        abstract = estrai_abstract_da_description(desc)
        if not pmid or not titolo:
            continue
        articoli.append({
            "pmid":       pmid,
            "titolo":     titolo.rstrip("."),
            "autori":     autori,
            "rivista":    rivista["nome"],
            "gruppo":     rivista.get("gruppo", "spec"),
            "data":       pubdate.strftime("%Y %b %d") if pubdate else "",
            "pubdate_dt": pubdate,
            "doi":        doi,
            "abstract":   abstract,
            "url":        link or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        })
    if not articoli:
        # Due cause possibili, e il messaggio non deve suggerirne una sola:
        # un ISSN errato (feed sempre vuoto) o un'indisponibilità temporanea di
        # PubMed (feed vuoto solo oggi). Se la rivista ha prodotto articoli nelle
        # settimane precedenti, l'ISSN è giusto e si tratta della seconda.
        log.error(
            f"  {rivista['nlmta']}: FEED VUOTO (ISSN {rivista['issn']}). "
            "Se la rivista funzionava nei run precedenti è un'indisponibilità "
            "temporanea di PubMed; se non ha mai prodotto articoli, verificare "
            "l'ISSN (per le riviste solo online provare l'eISSN)."
        )
    else:
        log.info(f"  {rivista['nlmta']}: {len(articoli)} articoli dal feed")
    return articoli


def _parse_abstract(art_el):
    """Ricompone l'abstract, che PubMed espone spesso in sezioni etichettate."""
    parti = []
    for el in art_el.findall("./Abstract/AbstractText"):
        testo = "".join(el.itertext()).strip()
        if not testo:
            continue
        etichetta = (el.get("Label") or "").strip()
        parti.append(f"{etichetta}: {testo}" if etichetta else testo)
    return re.sub(r"\s+", " ", " ".join(parti)).strip()


def _efetch_lotto(pmids):
    """Una richiesta efetch per un lotto di PMID. Solleva se non riesce."""
    campi = {
        "db": "pubmed",
        "id": ",".join(pmids),
        "retmode": "xml",
        "tool": cfg.NCBI_TOOL,
    }
    if cfg.NCBI_EMAIL:
        campi["email"] = cfg.NCBI_EMAIL
    req = urllib.request.Request(
        cfg.EFETCH_URL,
        data=urllib.parse.urlencode(campi).encode("utf-8"),
        headers={"User-Agent": f"{cfg.NCBI_TOOL} (PubMed digest)"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=cfg.EFETCH_TIMEOUT) as r:
        xml = r.read()

    dettagli = {}
    radice = ET.fromstring(xml)
    for art in radice.findall(".//PubmedArticle"):
        pmid_el = art.find("./MedlineCitation/PMID")
        art_el = art.find("./MedlineCitation/Article")
        if pmid_el is None or art_el is None or not pmid_el.text:
            continue
        tipi = [
            (t.text or "").strip()
            for t in art_el.findall("./PublicationTypeList/PublicationType")
        ]
        dettagli[pmid_el.text.strip()] = {
            "abstract": _parse_abstract(art_el),
            "pubtypes": [t for t in tipi if t],
        }
    return dettagli


def arricchisci_con_efetch(articoli):
    """Sostituisce l'abstract del feed con quello vero e aggiunge i PublicationType.
    In caso di errore degrada in silenzio: gli articoli restano com'erano e il
    filtro sui titoli fa da rete di sicurezza."""
    pmids = [a["pmid"] for a in articoli if a.get("pmid")]
    if not pmids:
        return articoli

    dettagli = {}
    for i in range(0, len(pmids), cfg.EFETCH_BATCH):
        lotto = pmids[i:i + cfg.EFETCH_BATCH]
        for tentativo in range(cfg.EFETCH_RETRY + 1):
            try:
                dettagli.update(_efetch_lotto(lotto))
                break
            except Exception as e:
                ultimo = tentativo == cfg.EFETCH_RETRY
                log.warning(
                    f"efetch lotto {i // cfg.EFETCH_BATCH + 1} "
                    f"tentativo {tentativo + 1}/{cfg.EFETCH_RETRY + 1} fallito: {e}"
                    + ("" if ultimo else " - riprovo")
                )
                if ultimo:
                    log.error("efetch non disponibile: proseguo con i dati del feed RSS")
                else:
                    time.sleep(2 * (tentativo + 1))
        time.sleep(0.4)   # NCBI: max 3 richieste/secondo senza chiave API

    recuperati = 0
    for a in articoli:
        d = dettagli.get(a["pmid"])
        if not d:
            continue
        a["pubtypes"] = d["pubtypes"]
        # Si sostituisce solo se efetch porta piu' testo: mai un peggioramento.
        if len(d["abstract"]) > len(a.get("abstract") or ""):
            if len(a.get("abstract") or "") < cfg.ABSTRACT_MIN_CHARS <= len(d["abstract"]):
                recuperati += 1
            a["abstract"] = d["abstract"]

    log.info(
        f"efetch: dettagli per {len(dettagli)}/{len(pmids)} PMID, "
        f"{recuperati} articoli recuperati con abstract prima assente"
    )
    return articoli


def escluso_per_pubtype(articolo):
    """(True, tipo) se un PublicationType e' nella lista di esclusione."""
    for t in articolo.get("pubtypes") or []:
        if t in cfg.PUBTYPE_ESCLUSI:
            return True, t
    return False, ""


def raccogli_candidati(giorni=None):
    """Ricerca POCUS in tutta PubMed (EDAT); ogni candidato va poi validato con AI."""
    giorni = giorni or cfg.GIORNI_RICERCA
    log.info(f"Ricerca POCUS in tutta PubMed: ultimi {giorni} giorni (EDAT)")
    unici = cerca_articoli_pubmed(giorni=giorni)
    candidati = []
    scartati_pubtype = scartati_titolo = scartati_abstract = scartati_pocus = 0
    for a in unici:
        escluso, tipo = escluso_per_pubtype(a)
        if escluso:
            scartati_pubtype += 1
            log.info(f"    [scarto/pubtype {tipo}] {a['titolo'][:80]}")
            continue
        if escluso_per_titolo(a["titolo"]):
            scartati_titolo += 1
            log.info(f"    [scarto/titolo] {a['titolo'][:90]}")
            continue
        if not a["abstract"] or len(a["abstract"]) < cfg.ABSTRACT_MIN_CHARS:
            scartati_abstract += 1
            log.info(f"    [scarto/abstract {len(a['abstract'] or '')}c] {a['titolo'][:90]}")
            continue
        if not potenzialmente_pocus(a["titolo"], a["abstract"]):
            scartati_pocus += 1
            log.info(f"    [scarto/non POCUS] {a['titolo'][:90]}")
            continue
        candidati.append(a)
    log.info(
        f"ESearch: {len(unici)} articoli -> scarti: {scartati_pubtype} pubtype, "
        f"{scartati_titolo} titolo, {scartati_abstract} abstract, "
        f"{scartati_pocus} non-POCUS -> {len(candidati)} da classificare con AI"
    )
    return candidati

def corpo_claude(modello, max_tokens, messaggi, effort=None):
    """Corpo della richiesta per Sonnet 5.6: il ragionamento non si puo' spegnere (accetta solo
    "adaptive"; "disabled" e "between_tools" danno HTTP 400), si regola con output_config.effort.
    Ragionamento e risposta stanno nello stesso max_tokens, quindi il tetto ha un margine: si
    pagano solo i token usati davvero."""
    return {
        "model":         modello,
        "max_tokens":    min(int(max_tokens * 1.5) + 2000, MAX_TOKENS_TETTO),
        "thinking":      {"type": "adaptive"},
        "output_config": {"effort": effort or cfg.EFFORT_CLAUDE},
        "messages":      messaggi,
    }


def testo_risposta(data):
    """L'ultimo blocco di testo: la risposta puo' iniziare con blocchi "thinking"."""
    testi = [b.get("text", "") for b in data.get("content") or [] if b.get("type") == "text"]
    return next((t.strip() for t in reversed(testi) if t.strip()), "")


ATTESA_CLAUDE_S  = 120     # le chiamate durano 5-20 s (prove del 27/12/2026)
MAX_TOKENS_TETTO = 20000   # sotto la soglia oltre cui l'API chiede lo streaming


def chiama_claude(prompt, max_tokens=1500, system=None):
    # NB: NON passare "temperature" e NON far terminare la conversazione con un
    # turno "assistant": questo modello rifiuta entrambi con HTTP 400 (verificato
    # il 03/08/2026). Il formato JSON e' garantito dal prompt e da
    # _estrai_json_array, che tollera fence markdown e testo di contorno.
    messaggi = [{"role": "user", "content": prompt}]
    corpo = corpo_claude(cfg.ANTHROPIC_MODEL, max_tokens, messaggi)
    if system:
        corpo["system"] = system
    payload = json.dumps(corpo).encode("utf-8")
    # Retry con backoff su rate-limit (429) e errori server transitori (5xx).
    ultimo_errore = None
    ritardi = 0
    for attempt in range(4):
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=payload,
            headers={
                "Content-Type":      "application/json",
                "x-api-key":         cfg.ANTHROPIC_API_KEY,
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=ATTESA_CLAUDE_S) as r:
                data = json.loads(r.read().decode("utf-8"))
            uso = data.get("usage") or {}
            fine = data.get("stop_reason")
            log.info(f"Claude: {uso.get('input_tokens')} token in, "
                     f"{uso.get('output_tokens')} token out (stop: {fine})")
            if fine == "refusal":
                raise RuntimeError(f"Claude ha rifiutato la richiesta: {data.get('stop_details')}")
            testo = testo_risposta(data)
            if fine == "max_tokens" and corpo["max_tokens"] < MAX_TOKENS_TETTO:
                # ragionamento + risposta non sono stati nel tetto: una ripetizione al massimo
                log.warning(f"Anthropic API: risposta troncata a {corpo['max_tokens']} token, "
                            f"riprovo con max_tokens={MAX_TOKENS_TETTO}")
                corpo["max_tokens"] = MAX_TOKENS_TETTO
                payload = json.dumps(corpo).encode("utf-8")
                continue
            if not testo:
                raise RuntimeError(f"Nessun blocco di testo nella risposta API (stop_reason={fine})")
            return testo
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8")
            ultimo_errore = f"Anthropic API errore {e.code}: {body[:400]}"
            if e.code == 429 or 500 <= e.code < 600:
                attesa = 2 ** attempt
                log.warning(f"{ultimo_errore} — retry tra {attesa}s ({attempt+1}/4)")
                time.sleep(attesa)
                continue
            raise RuntimeError(ultimo_errore)
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                http.client.HTTPException) as e:
            # anche la risposta che non arriva in tempo o si interrompe a meta': urllib
            # non le trasforma in URLError
            ultimo_errore = f"Anthropic API errore di rete: {e}"
            if isinstance(e, TimeoutError):
                # due attese piene al massimo, per non consumare il tempo del run
                ritardi += 1
                if ritardi >= 2:
                    break
            attesa = 2 ** attempt
            log.warning(f"{ultimo_errore} — retry tra {attesa}s ({attempt+1}/4)")
            time.sleep(attesa)
    raise RuntimeError(ultimo_errore or "Anthropic API: fallito dopo i retry")


def componi_digest(graduatoria):
    """Dai fino ad ARTICOLI_RICHIESTI in graduatoria estrae ARTICOLI_FINALI,
    garantendo almeno MIN_EM_GEN articoli da riviste di urgenza o generaliste.
    Gli scambi avvengono solo fra articoli gia' selezionati dal modello: non si
    reintroduce mai materiale non vagliato."""
    scelti = graduatoria[:cfg.ARTICOLI_FINALI]
    panchina = graduatoria[cfg.ARTICOLI_FINALI:]

    def prioritario(a):
        return a.get("gruppo") in cfg.GRUPPI_PRIORITARI

    mancanti = cfg.MIN_EM_GEN - sum(1 for a in scelti if prioritario(a))
    while mancanti > 0:
        # candidato in entrata: il primo em/gen in panchina (ordine = rilevanza)
        entra = next((a for a in panchina if prioritario(a)), None)
        # candidato in uscita: lo specialistico peggio piazzato fra i scelti
        esce = next((a for a in reversed(scelti) if not prioritario(a)), None)
        if entra is None or esce is None:
            log.warning(
                f"Quota nucleo tematico non raggiunta: mancano {mancanti} "
                "- nessuno scambio possibile in graduatoria"
            )
            break
        log.info(
            f"    scambio per quota AREA: entra {entra['pmid']} ({entra['rivista']}), "
            f"esce {esce['pmid']} ({esce['rivista']})"
        )
        scelti[scelti.index(esce)] = entra
        panchina.remove(entra)
        mancanti -= 1

    # si ripristina l'ordine di rilevanza deciso dal modello
    scelti.sort(key=lambda a: graduatoria.index(a))
    n_prior = sum(1 for a in scelti if prioritario(a))
    etichette = "/".join(sorted(cfg.ETICHETTA_GRUPPO.get(g, g)
                                for g in cfg.GRUPPI_PRIORITARI))
    log.info(f"Composizione: {n_prior} da riviste {etichette} su {len(scelti)}")
    return scelti


def filtra_top_articoli(candidati):
    # La classificazione clinica AI e' obbligatoria anche con <=5 candidati.
    if not candidati:
        return []

    # Tetto ai candidati inviati al modello: con molte riviste il prompt cresce in
    # fretta e una lista troppo lunga peggiora la selezione oltre che i costi.
    if len(candidati) > cfg.MAX_CANDIDATI_PROMPT:
        log.warning(
            f"{len(candidati)} candidati: ne invio al filtro i "
            f"{cfg.MAX_CANDIDATI_PROMPT} piu' recenti"
        )
        candidati = sorted(
            candidati,
            key=lambda a: a["pubdate_dt"] or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )[:cfg.MAX_CANDIDATI_PROMPT]

    blocchi = []
    for a in candidati:
        blocchi.append(
            f"PMID: {a['pmid']}\n"
            f"RIVISTA: {a['rivista']} ({a['data']})\n"
            f"AREA: {cfg.ETICHETTA_GRUPPO.get(a.get('gruppo'), 'specialistica')}\n"
            f"TIPO: {', '.join(a.get('pubtypes') or []) or 'non disponibile'}\n"
            f"TITOLO: {a['titolo']}\n"
            f"ABSTRACT: {a['abstract'][:cfg.ABSTRACT_MAX_FILTRO]}"
        )
    prompt = cfg.PROMPT_FILTRO_RILEVANZA.format(
        n=cfg.ARTICOLI_RICHIESTI,
        n_finali=cfg.ARTICOLI_FINALI,
        articoli="\n\n---\n\n".join(blocchi),
    )
    log.info(
        f"Claude filtra {len(candidati)} candidati -> {cfg.ARTICOLI_RICHIESTI} in "
        f"graduatoria, {cfg.ARTICOLI_FINALI} pubblicati"
    )
    if cfg.DRY_RUN:
        log.info("--- CANDIDATI INVIATI AL FILTRO ---")
        for a in candidati:
            tipi = ", ".join(a.get("pubtypes") or []) or "tipo n/d"
            log.info(f"    {a['pmid']} [{a['rivista']}] ({tipi}) {a['titolo'][:100]}")
        log.info("--- FINE CANDIDATI ---")

    map_pmid = {a["pmid"]: a for a in candidati}
    selezionati = []
    scartati_diversita = []
    conteggio_temi = {}
    try:
        risposta = chiama_claude(
            prompt,
            max_tokens=cfg.MAX_TOKENS_FILTRO,
            system=cfg.SYSTEM_FILTRO,
        )
        for voce in _estrai_json_array(risposta):
            if len(selezionati) >= cfg.ARTICOLI_RICHIESTI:
                break
            if not isinstance(voce, dict):
                continue
            pmid   = str(voce.get("pmid", "")).strip()
            tema   = (str(voce.get("tema", "")).strip().lower() or "n/d")
            perche = str(voce.get("perche", "")).strip()

            # Il PMID deve esistere tra i candidati: blocca le allucinazioni.
            if pmid not in map_pmid:
                log.warning(f"    PMID non tra i candidati, ignorato: {pmid!r}")
                continue
            if any(a["pmid"] == pmid for a in selezionati):
                continue
            # Vincolo di diversita' applicato in codice, non solo nel prompt.
            if conteggio_temi.get(tema, 0) >= cfg.MAX_PER_TEMA:
                log.info(f"    [{pmid}] rinviato in riserva: tema '{tema}' gia' saturo")
                scartati_diversita.append(map_pmid[pmid])
                continue

            conteggio_temi[tema] = conteggio_temi.get(tema, 0) + 1
            selezionati.append(map_pmid[pmid])
            log.info(f"    [{pmid}] {tema} -- {perche}")
    except Exception as e:
        log.error(f"Filtro Claude fallito ({e}); si procede con il fallback per data")

    # NESSUN RIEMPIMENTO: pubblica solo gli articoli confermati pertinenti
    # dal modello. In caso di errore AI, nessun articolo viene pubblicato.
    if not selezionati:
        log.error("Nessun articolo validato come POCUS: invio da annullare")
        return []

    selezionati = componi_digest(selezionati)
    log.info(f"Selezione finale: {len(selezionati)} articoli")
    return selezionati


def _voce_sintesi(voce):
    """Normalizza e valida un oggetto della risposta di sintesi.
    Restituisce (pmid, dati) oppure None se la voce e' inutilizzabile."""
    if not isinstance(voce, dict):
        return None
    pmid = str(voce.get("pmid", "")).strip()
    if not pmid:
        return None
    # Il tipo alimenta un badge HTML: se il modello inventa un valore fuori
    # whitelist lo si azzera, cosi' il badge semplicemente non compare.
    tipo = str(voce.get("tipo", "")).strip().lower()
    if tipo and tipo not in cfg.TIPI_ARTICOLO:
        log.warning(f"    PMID {pmid}: tipo '{tipo}' fuori whitelist, ignorato")
        tipo = ""
    return pmid, {
        "sintesi_it": str(voce.get("sintesi", "")).strip(),
        "rilevanza":  str(voce.get("rilevanza", "")).strip(),
        "limite":     str(voce.get("limite", "")).strip(),
        "tipo":       tipo,
    }


def forza_tipo_revisione(art):
    """Il badge delle sintesi di letteratura non si chiede al modello: si deduce dai
    PublicationType di PubMed, che sono esatti. Il modello tendeva a etichettarle
    "esplorativo" anche con istruzione esplicita."""
    tipi = set(art.get("pubtypes") or [])
    if "Meta-Analysis" in tipi:
        return art
    if tipi & cfg.PUBTYPE_REVISIONE:
        if art.get("tipo") != "revisione":
            log.info(
                f"    PMID {art['pmid']}: tipo '{art.get('tipo') or 'vuoto'}' -> "
                "'revisione' (imposto da PublicationType)"
            )
        art["tipo"] = "revisione"
    return art


def _sintesi_vuota(art):
    art["sintesi_it"] = art.get("sintesi_it") or ""
    art["rilevanza"]  = art.get("rilevanza")  or ""
    art["limite"]     = art.get("limite")     or ""
    art["tipo"]       = art.get("tipo")       or ""
    return art


def sintetizza_articolo(art):
    """Sintesi di un singolo articolo (fallback)."""
    prompt = cfg.PROMPT_SINTESI.format(
        pmid=art["pmid"],
        titolo=art["titolo"],
        autori=art["autori"],
        rivista=art["rivista"],
        data=art["data"],
        abstract=(art["abstract"][:cfg.ABSTRACT_MAX_SINTESI]
                  if art["abstract"] else "(non disponibile)"),
    )
    try:
        risposta = chiama_claude(
            prompt,
            max_tokens=cfg.MAX_TOKENS_SINTESI_SINGOLA,
            system=cfg.SYSTEM_SINTESI,
        )
        voci = _estrai_json_array(risposta)
        esito = _voce_sintesi(voci[0]) if voci else None
        if not esito or not esito[1]["sintesi_it"]:
            raise ValueError("risposta priva di sintesi utilizzabile")
        # Si usa sempre il PMID dell'articolo, non quello riportato dal modello.
        art.update(esito[1])
    except Exception as e:
        log.error(f"Sintesi fallita PMID {art['pmid']}: {e}")
        _sintesi_vuota(art)
    return art


def sintetizza_articoli(articoli):
    """Sintetizza tutti gli articoli in UNA chiamata API.
    Se dalla risposta manca qualche articolo, recupera i mancanti con
    chiamate singole (fallback)."""
    blocchi = []
    for a in articoli:
        blocchi.append(
            f"PMID: {a['pmid']}\n"
            f"Titolo: {a['titolo']}\n"
            f"Autori: {a['autori']}\n"
            f"Rivista: {a['rivista']} ({a['data']})\n"
            f"Abstract: {a['abstract'][:cfg.ABSTRACT_MAX_SINTESI] if a['abstract'] else '(non disponibile)'}"
        )
    prompt = cfg.PROMPT_SINTESI_MULTI.format(articoli="\n\n---\n\n".join(blocchi))
    log.info(f"Sintesi unica di {len(articoli)} articoli con Claude...")

    per_pmid = {}
    try:
        risposta = chiama_claude(
            prompt,
            max_tokens=cfg.MAX_TOKENS_SINTESI_MULTI,
            system=cfg.SYSTEM_SINTESI,
        )
        for voce in _estrai_json_array(risposta):
            esito = _voce_sintesi(voce)
            if esito and esito[1]["sintesi_it"]:
                per_pmid[esito[0]] = esito[1]
        log.info(f"Sintesi ricevute per {len(per_pmid)}/{len(articoli)} articoli")
    except Exception as e:
        log.error(f"Sintesi multipla fallita: {e}")

    for art in articoli:
        dati = per_pmid.get(art["pmid"])
        if dati:
            art.update(dati)
            forza_tipo_revisione(art)
        else:
            log.warning(f"PMID {art['pmid']} assente dalla sintesi multipla - fallback singolo")
            sintetizza_articolo(art)
            forza_tipo_revisione(art)
            time.sleep(1)
    return articoli


def build_html_scheda(a, indice, wl):
    """Pagina HTML autonoma con un singolo articolo, pensata per lo screenshot.
    Esclude l'abstract originale: la scheda resta di altezza leggibile."""
    meta_tipo = cfg.TIPI_ARTICOLO.get(a.get("tipo") or "")
    badge_html = (
        f'<span style="font-family:monospace;font-size:11px;font-weight:700;'
        f'letter-spacing:1.5px;text-transform:uppercase;color:#ffffff;'
        f'background:{meta_tipo["colore"]};padding:4px 9px;border-radius:3px;'
        f'margin-left:12px;">{esc(meta_tipo["label"])}</span>'
    ) if meta_tipo else ""

    limite_txt = (a.get("limite") or "").strip()
    limite_html = "" if (not limite_txt or limite_txt == cfg.LIMITE_NON_DESUMIBILE) else f"""
        <div style="font-family:Georgia,serif;font-size:14px;color:#6f6152;line-height:1.55;
                    margin:0 0 18px;padding:12px 18px;background:#fbf9f4;
                    border-left:3px solid #c9bda6;">
          <span style="font-family:monospace;font-size:10px;letter-spacing:1.5px;
                       text-transform:uppercase;color:#a08c6b;">Limite</span><br/>
          {esc(limite_txt)}
        </div>"""

    rilevanza_html = (
        f'<br/><br/><strong style="color:{cfg.COLOR_ACCENT};">{esc(a["rilevanza"])}</strong>'
        if a.get("rilevanza") else ""
    )
    sintesi_html = f"""
        <div style="background:#f7f4ef;border-left:3px solid {cfg.COLOR_ACCENT};
                    padding:16px 20px;font-family:Georgia,serif;font-size:15.5px;
                    color:#2a2a2a;line-height:1.65;margin-bottom:18px;">
          {esc(a['sintesi_it'])}{rilevanza_html}
        </div>""" if a.get("sintesi_it") else ""

    doi_txt = f' &nbsp;&middot;&nbsp; DOI {esc(a["doi"])}' if a.get("doi") else ""

    return f"""<!DOCTYPE html>
<html lang="it"><head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#ffffff;width:{cfg.IMG_LARGHEZZA}px;">
  <div style="background:{cfg.COLOR_ACCENT};height:5px;"></div>
  <div style="background:{cfg.COLOR_DARK};padding:16px 34px;">
    <div style="font-family:monospace;font-size:10px;color:#8a8a8a;letter-spacing:3px;
                text-transform:uppercase;">{esc(cfg.NOME_SERVIZIO)}</div>
    <div style="font-family:monospace;font-size:11px;color:#cfcfcf;letter-spacing:1px;
                margin-top:6px;">
      {esc(cfg.NOME_NEWSLETTER)} &middot; Settimana {esc(wl['settimana'])}/{esc(wl['anno'])}
    </div>
  </div>
  <div style="padding:26px 34px 30px;">
    <div style="margin-bottom:14px;">
      <span style="font-family:monospace;font-size:15px;color:{cfg.COLOR_ACCENT};
                   font-weight:700;">{str(indice).zfill(2)}</span>
      <span style="font-family:monospace;font-size:12px;color:#aaa;margin-left:10px;">{esc(a['rivista'])} &middot; {esc(a['data'])}</span>{badge_html}
    </div>
    <div style="font-family:Georgia,serif;font-size:23px;font-weight:700;color:#1a1a1a;
                line-height:1.32;margin-bottom:8px;">{esc(a['titolo'])}</div>
    <div style="font-family:monospace;font-size:12.5px;color:#999;font-style:italic;
                margin-bottom:20px;">{esc(a['autori'])}</div>
    {sintesi_html}
    {limite_html}
    <div style="font-family:monospace;font-size:11px;color:#0a4d68;border-top:1px solid #e8e3db;
                padding-top:12px;">PubMed {esc(a['pmid'])}{doi_txt}</div>
  </div>
</body></html>"""


def genera_immagini(articoli):
    """Una scheda PNG per articolo, con Chromium headless via Playwright.
    Non e' mai bloccante: se qualcosa fallisce si prosegue senza immagini."""
    if not cfg.IMMAGINI_ABILITATE:
        return []
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.error("Playwright non installato: nessuna immagine generata")
        return []

    wl = numero_settimana()
    os.makedirs(cfg.IMG_DIR, exist_ok=True)
    tmp = tempfile.mkdtemp()
    percorsi = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])
            # Viewport basso di partenza: lo screenshot full_page prende il
            # massimo fra contenuto e viewport, quindi un viewport alto
            # aggiungerebbe spazio bianco in fondo a ogni scheda.
            pagina = browser.new_page(
                viewport={"width": cfg.IMG_LARGHEZZA, "height": 200},
                device_scale_factor=cfg.IMG_SCALA,
            )
            for i, a in enumerate(articoli, 1):
                f = os.path.join(tmp, f"scheda{i}.html")
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(build_html_scheda(a, i, wl))
                pagina.goto(pathlib.Path(f).as_uri(),
                            wait_until="networkidle", timeout=cfg.IMG_TIMEOUT_MS)
                # Si misura l'altezza reale e vi si adatta il viewport: la scheda
                # risulta ritagliata esattamente sul contenuto.
                altezza = max(int(pagina.evaluate(
                    "Math.ceil(document.documentElement.scrollHeight)"
                )), 200)
                pagina.set_viewport_size(
                    {"width": cfg.IMG_LARGHEZZA, "height": altezza}
                )
                nome = f"digest-s{str(wl['settimana']).zfill(2)}-{str(i).zfill(2)}.png"
                dest = os.path.join(cfg.IMG_DIR, nome)
                pagina.screenshot(path=dest, full_page=True)
                percorsi.append(dest)
                kb = os.path.getsize(dest) // 1024
                log.info(
                    f"    immagine {i}/{len(articoli)}: {nome} "
                    f"({cfg.IMG_LARGHEZZA}x{altezza} CSS, {kb} KB)"
                )
            browser.close()
    except Exception as e:
        log.error(f"Generazione immagini interrotta: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    tot_mb = sum(os.path.getsize(p) for p in percorsi) / 1e6
    log.info(f"Immagini generate: {len(percorsi)}/{len(articoli)} ({tot_mb:.1f} MB)")
    if tot_mb > cfg.IMG_MAX_MB:
        log.warning(f"Allegati oltre {cfg.IMG_MAX_MB} MB: non verranno allegati")
        return []
    return percorsi


def _multipart(campi, file_campo=None, file_path=None):
    """Costruisce un corpo multipart/form-data senza dipendenze esterne."""
    conf = uuid.uuid4().hex
    parti = []
    for k, v in campi.items():
        parti.append(
            f'--{conf}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
            .encode("utf-8")
        )
    if file_campo and file_path:
        with open(file_path, "rb") as f:
            dati = f.read()
        nome = os.path.basename(file_path)
        parti.append(
            f'--{conf}\r\nContent-Disposition: form-data; name="{file_campo}"; '
            f'filename="{nome}"\r\nContent-Type: image/png\r\n\r\n'.encode("utf-8")
        )
        parti.append(dati)
        parti.append(b"\r\n")
    parti.append(f"--{conf}--\r\n".encode("utf-8"))
    return b"".join(parti), f"multipart/form-data; boundary={conf}"


def _fb_post(percorso_api, campi, file_path=None):
    url = f"https://graph.facebook.com/{cfg.FB_API_VERSION}/{percorso_api}"
    campi = dict(campi, access_token=cfg.FB_PAGE_TOKEN)
    if file_path:
        corpo, ctype = _multipart(campi, "source", file_path)
    else:
        corpo = urllib.parse.urlencode(campi).encode("utf-8")
        ctype = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=corpo,
                                 headers={"Content-Type": ctype}, method="POST")
    with urllib.request.urlopen(req, timeout=cfg.FB_TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8"))


def testo_post_facebook(articoli, wl):
    """Didascalia del post: intestazione, elenco numerato, chiusura."""
    righe = [cfg.FB_INTESTAZIONE.format(
        settimana=wl["settimana"], anno=wl["anno"], n=len(articoli))]
    for i, a in enumerate(articoli, 1):
        meta = cfg.TIPI_ARTICOLO.get(a.get("tipo") or "")
        etichetta = f" [{meta['label'].upper()}]" if meta else ""
        righe.append(
            f"{str(i).zfill(2)}{etichetta} {a['titolo']}\n"
            f"{a['rivista']} — pubmed.ncbi.nlm.nih.gov/{a['pmid']}"
        )
    righe.append(cfg.FB_CHIUSURA)
    return "\n\n".join(righe)


def prossimi_slot_feriali(n):
    """Le prossime n date feriali all'ora configurata, fuso di Roma.
    Salta gli slot gia' passati o troppo vicini: l'API rifiuta orari a meno di
    10 minuti da adesso."""
    tz = ZoneInfo(cfg.FB_FUSO)
    adesso = datetime.now(tz)
    slot, giorno = [], adesso.date()
    while len(slot) < n:
        quando = datetime.combine(giorno, dt_time(cfg.FB_ORA, cfg.FB_MINUTO), tzinfo=tz)
        if giorno.weekday() in cfg.FB_GIORNI_FERIALI and \
           quando > adesso + timedelta(minutes=15):
            slot.append(quando)
        giorno += timedelta(days=1)
    return slot


def testo_post_articolo(a, indice, totale, wl):
    meta = cfg.TIPI_ARTICOLO.get(a.get("tipo") or "")
    limite = (a.get("limite") or "").strip()
    auguri = cfg.AUGURI + "\n\n" if cfg.AUGURI and indice == 1 else ""      # solo in testa al primo post
    return auguri + cfg.POST_GIORNALIERO.format(
        settimana=wl["settimana"], anno=wl["anno"], i=indice, tot=totale,
        titolo=a["titolo"], rivista=a["rivista"], data=a["data"],
        badge=f" · {meta['label'].upper()}" if meta else "",
        sintesi=a.get("sintesi_it") or "",
        rilevanza=a.get("rilevanza") or "",
        limite=f"\n\nLimite: {limite}" if limite and limite != cfg.LIMITE_NON_DESUMIBILE else "",
        pmid=a["pmid"],
    )


def pubblica_facebook_programmata(immagini, articoli, wl):
    """Un post per articolo, uno per giorno feriale, tutti creati adesso e
    programmati. A pubblicarli e' Facebook."""
    coppie = list(zip(immagini, articoli))
    slot = prossimi_slot_feriali(len(coppie))
    ok = 0
    creati = []
    for k, ((percorso, art), quando) in enumerate(zip(coppie, slot), 1):
        try:
            # La foto si carica non pubblicata, poi il post di feed la allega
            # e viene programmato: e' il percorso documentato per lo scheduling.
            r = _fb_post(f"{cfg.FB_PAGE_ID}/photos", {"published": "false"},
                         file_path=percorso)
            campi = {
                "message": testo_post_articolo(art, k, len(coppie), wl),
                "attached_media[0]": json.dumps({"media_fbid": r["id"]}),
                "published": "false",
                "scheduled_publish_time": str(int(quando.timestamp())),
            }
            p = _fb_post(f"{cfg.FB_PAGE_ID}/feed", campi)
            log.info(
                f"    post {k}/{len(coppie)} programmato per "
                f"{quando.strftime('%a %d/%m %H:%M')} -> {p.get('id')}"
            )
            if p.get("id"):
                creati.append((p["id"], art))
            ok += 1
        except urllib.error.HTTPError as e:
            log.error(f"    post {k} HTTP {e.code}: "
                      f"{e.read().decode('utf-8', 'replace')[:300]}")
        except Exception as e:
            log.error(f"    post {k} fallito: {e}")

    log.info(f"Facebook: {ok}/{len(coppie)} post programmati")
    if creati:
        # Non bloccante: a questo punto email e post Facebook sono gia' andati
        # a buon fine; un errore sul messaggio per il gruppo non deve far
        # fallire l'intero run.
        try:
            scrivi_post_gruppo(creati[0][0], creati[0][1], wl)
        except Exception as e:
            log.error(f"Messaggio per il gruppo non scritto: {e}")
    if ok and slot[-1].date() - slot[0].date() > timedelta(days=6):
        log.warning(
            "Gli slot superano i 6 giorni: l'ultimo post cadrebbe dopo il digest "
            "successivo. Valutare di anticipare FB_ORA o la corsa settimanale."
        )
    return ok > 0


def prossimi_slot_corsi(n):
    """Slot feriali per i post sui corsi: stesso criterio di prossimi_slot_feriali,
    ma a un orario proprio (FB_ORA_CORSI) per non sovrapporsi ai post degli articoli."""
    tz = ZoneInfo(cfg.FB_FUSO)
    adesso = datetime.now(tz)
    slot, giorno = [], adesso.date()
    while len(slot) < n:
        quando = datetime.combine(giorno, dt_time(cfg.FB_ORA_CORSI, cfg.FB_MINUTO_CORSI),
                                  tzinfo=tz)
        if giorno.weekday() in cfg.FB_GIORNI_FERIALI and \
           quando > adesso + timedelta(minutes=15):
            slot.append(quando)
        giorno += timedelta(days=1)
    return slot


def registra_controlli(articoli):
    """Controllo automatico delle sintesi (controlli.py): solo log e archivio, nessuna chiamata
    API. Mai bloccante."""
    for art in articoli:
        try:
            art["lint"] = controlli.controlla_sintesi(art)
        except Exception as e:
            log.warning(f"Controllo della sintesi non eseguito (PMID {art.get('pmid')}): {e}")
            continue
        if art["lint"]:
            log.warning(f"    PMID {art['pmid']}: controllo sintesi ({len(art['lint'])}): "
                        + " | ".join(art["lint"][:5]))
    puliti = sum(1 for a in articoli if a.get("lint") == [])
    log.info(f"Controllo delle sintesi: {puliti}/{len(articoli)} senza osservazioni")
    return articoli


def salva_archivio(wl, pubblicati):
    """Gli articoli scelti (con sintesi) in un JSON per settimana: il workflow lo carica come
    artifact e ripubblica.py lo usa per rifare solo i Reel falliti, senza nuove chiamate a Claude.
    Mai bloccante."""
    if not cfg.ARCHIVIO_ABILITATO:
        return None
    try:
        os.makedirs(cfg.ARCHIVIO_DIR, exist_ok=True)
        nome = cfg.ARCHIVIO_FILE.format(settimana=str(wl["settimana"]).zfill(2), anno=wl["anno"])
        percorso = os.path.join(cfg.ARCHIVIO_DIR, nome)
        doc = {
            "settimana": wl["settimana"],
            "anno": wl["anno"],
            "wl": wl,
            "generato_utc": datetime.now(timezone.utc).isoformat(),
            "modello": cfg.ANTHROPIC_MODEL,
            "dry_run": cfg.DRY_RUN,
            "pubblicati": [{k: v for k, v in a.items() if not k.endswith("_dt")} for a in pubblicati],
        }
        with open(percorso, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2, default=str)
        log.info(f"Archivio scritto in {percorso}")
        return percorso
    except Exception as e:
        log.warning(f"Archivio non scritto: {e}")
        return None


def pubblica_instagram(articoli, immagini, wl, dry_run=False):
    """Instagram, mai bloccante: un carosello con le schede essenziali degli articoli e la
    locandina del corso POCUS (ogni settimana, a prescindere dalla frequenza di Telegram e
    mail), e il Reel con le stesse diapositive."""
    try:
        if not getattr(cfg, "IG_ABILITATO", True):
            return None
        if not dry_run and not instagram.configurato(cfg):
            log.info("Instagram: non configurato (IG_USER_ID / FB_PAGE_ID / IG_PAGE_TOKEN) - salto")
            return None
        schede, parole = instagram.genera_schede(articoli, wl, cfg,
                                                 os.path.join(cfg.IG_DIR, "schede"))
        schede = schede or immagini        # ripiego: le schede della mail
        corsi_ig = avvisi.carica_corsi("pocus", base_url=cfg.URL_RAW_REPO,
                                       ignora_frequenza=True, massimo=2)
        copertina = instagram.genera_copertina_iscrizione(
            cfg, os.path.join(cfg.IG_DIR, "schede", "copertina-iscrizione.png"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"))
        voci = instagram.assembla(copertina, schede, corsi_ig, getattr(cfg, "IG_LOGHI", None))
        didascalia = instagram.componi_didascalia(
            (cfg.IG_PREFISSO_PROVA if cfg.SOLO_INSTAGRAM else "")
            + cfg.IG_INTESTAZIONE.format(settimana=wl["settimana"], anno=wl["anno"]),
            [a.get("titolo_it") or a["titolo"] for a in articoli], corsi_ig,
            cfg.IG_CHIUSURA, cfg.IG_HASHTAG, data_leggibile=avvisi.data_leggibile)
        post = instagram.pubblica(voci, didascalia, cfg, dry_run=dry_run, parole=parole)
        pubblica_reel_podcast(wl, dry_run=dry_run)
        return post
    except Exception as e:
        log.error(f"Instagram non pubblicato: {e}")
        return None


def pubblica_reel_podcast(wl, dry_run=False):
    """Il Reel con l'estratto del podcast di questa corsa (se e' riuscito), come in EM. Mai
    bloccante. Id, 'dry-run' o None."""
    try:
        with open(cfg.PODCAST_ESITO, encoding="utf-8") as f:
            esito = json.load(f)
    except (OSError, ValueError):
        return None                      # nessun podcast in questa corsa (es. solo_instagram)
    mp4 = esito.get("mp4")
    if not esito.get("ok") or not mp4 or not os.path.exists(mp4):
        return None
    didascalia = instagram.componi_didascalia(
        cfg.IG_PODCAST_INTESTAZIONE.format(settimana=wl["settimana"], anno=wl["anno"]),
        [], None, cfg.IG_CHIUSURA, cfg.IG_HASHTAG)
    didascalia = instagram.con_credito_musica(didascalia, cfg, "PODCAST_MUSICA", "PODCAST_MUSICA_CREDITO")
    return instagram.pubblica_reel_podcast(mp4, esito.get("sezioni"), didascalia, cfg, dry_run=dry_run,
                                           saluti=esito.get("saluti"))


def pubblica_facebook_corsi(corsi):
    """Un post programmato per corso, uno per giorno feriale. Mai bloccante."""
    if not corsi or not cfg.FB_ABILITATO or not (cfg.FB_PAGE_ID and cfg.FB_PAGE_TOKEN):
        return False
    ok = 0
    for c, quando in zip(corsi, prossimi_slot_corsi(len(corsi))):
        try:
            campi = {"message": avvisi.testo_facebook(c), "published": "false",
                     "scheduled_publish_time": str(int(quando.timestamp()))}
            media = None
            if c.get("immagine_file") or c.get("immagine_url"):
                # Locandina: foto non pubblicata, poi allegata al post (come le schede).
                # Se il caricamento fallisce si programma il solo testo.
                try:
                    if c.get("immagine_file"):
                        media = _fb_post(f"{cfg.FB_PAGE_ID}/photos", {"published": "false"},
                                         file_path=c["immagine_file"])["id"]
                    else:
                        media = _fb_post(f"{cfg.FB_PAGE_ID}/photos",
                                         {"published": "false", "url": c["immagine_url"]})["id"]
                except Exception as e:
                    log.warning(f"    locandina non caricata ({e}): post solo testo")
            if media:
                campi["attached_media[0]"] = json.dumps({"media_fbid": media})
            elif c["link"]:
                campi["link"] = c["link"]
            p = _fb_post(f"{cfg.FB_PAGE_ID}/feed", campi)
            log.info(f"    corso '{c['titolo'][:50]}' programmato per "
                     f"{quando.strftime('%a %d/%m %H:%M')} -> {p.get('id')}")
            ok += 1
        except urllib.error.HTTPError as e:
            log.error(f"    post corso HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")
        except Exception as e:
            log.error(f"    post corso fallito: {e}")
    log.info(f"Facebook corsi: {ok}/{len(corsi)} post programmati")
    return ok > 0


def link_post(post_id):
    """Da '<page_id>_<post_id>' all'URL pubblico del post."""
    parti = str(post_id).split("_")
    if len(parti) == 2:
        return f"https://www.facebook.com/{parti[0]}/posts/{parti[1]}"
    return f"https://www.facebook.com/{post_id}"


def scrivi_post_gruppo(primo_id, primo_art, wl, link=None):
    """Prepara il messaggio da incollare a mano nel gruppo Facebook."""
    testo = cfg.POST_GRUPPO.format(
        nome=cfg.NOME_NEWSLETTER.split(" a cura")[0],
        settimana=wl["settimana"], anno=wl["anno"],
        primo_titolo=primo_art["titolo"],
        link=link or link_post(primo_id),
        pagina=cfg.FB_NOME_PAGINA,
    )
    with open(cfg.FB_FILE_GRUPPO, "w", encoding="utf-8") as f:
        f.write(testo)
    log.info(f"Messaggio per il gruppo scritto in {cfg.FB_FILE_GRUPPO}")
    return testo


def pubblica_facebook(immagini, articoli, wl):
    """Un unico post multi-foto sulla Pagina. Mai bloccante."""
    if not cfg.FB_ABILITATO:
        return False
    if not (cfg.FB_PAGE_ID and cfg.FB_PAGE_TOKEN):
        log.warning("Facebook non configurato (FB_PAGE_ID/FB_PAGE_TOKEN): salto")
        return False
    if not immagini:
        log.warning("Nessuna immagine da pubblicare su Facebook")
        return False

    if cfg.FB_UN_POST_AL_GIORNO:
        return pubblica_facebook_programmata(immagini, articoli, wl)

    try:
        # 1. Le foto si caricano NON pubblicate: restituiscono un id da allegare.
        media = []
        for p in immagini:
            r = _fb_post(f"{cfg.FB_PAGE_ID}/photos", {"published": "false"}, file_path=p)
            media.append(r["id"])
            log.info(f"    foto caricata: {os.path.basename(p)} -> {r['id']}")

        # 2. Un solo post di feed che le raccoglie tutte.
        campi = {"message": testo_post_facebook(articoli, wl)}
        for k, mid in enumerate(media):
            campi[f"attached_media[{k}]"] = json.dumps({"media_fbid": mid})
        r = _fb_post(f"{cfg.FB_PAGE_ID}/feed", campi)
        log.info(f"Post Facebook pubblicato: {r.get('id')} ({len(media)} foto)")
        return True
    except urllib.error.HTTPError as e:
        log.error(f"Facebook HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}")
    except Exception as e:
        log.error(f"Pubblicazione Facebook fallita: {e}")
    return False


def genera_podcast(articoli, wl, copione_file=None):
    """Il podcast della settimana, prima della mail: scrive articoli e schede in
    cfg.PODCAST_ARCHIVIO ed esegue 'podcast.py genera' in un processo separato, con un tempo massimo
    (cfg.PODCAST_TIMEOUT_MAIL). Con `copione_file` (array JSON) usa quel copione e salta Claude.
    Restituisce {"mp4": percorso, "mp3": percorso} (solo i file
    esistenti) o None. Mai eccezioni e mai bloccante: senza podcast la mail parte lo stesso."""
    try:
        if not getattr(cfg, "PODCAST_ABILITATO", False):
            return None
        if not cfg.PODCAST_DIPENDENZE_OK:
            log.warning("Podcast saltato: dipendenze non installate (vedi il passo del workflow)")
            return None
        if not cfg.GEMINI_API_KEY and cfg.PODCAST_MOTORE == "gemini":
            log.warning("Podcast non generato: manca il secret GEMINI_API_KEY")
            return None
        script = os.path.join(cfg.DIR_BASE, "podcast.py")
        if not os.path.exists(script):
            return None
        os.makedirs(cfg.PODCAST_DIR, exist_ok=True)
        schede, _ = instagram.genera_schede(articoli, wl, cfg, os.path.join(cfg.PODCAST_DIR, "schede"))
        if len(schede) != len(articoli):
            log.warning(f"Podcast: {len(schede)} schede per {len(articoli)} articoli, "
                        "nel video le mancanti sono sostituite dalla copertina")
            schede = []
        with open(cfg.PODCAST_ARCHIVIO, "w", encoding="utf-8") as f:
            json.dump({"settimana": wl["settimana"], "anno": wl["anno"], "pubblicati": articoli,
                       "immagini": [os.path.abspath(x) for x in schede]}, f, ensure_ascii=False,
                      default=str)
        try:
            os.remove(cfg.PODCAST_ESITO)          # mai leggere l'esito di una corsa precedente
        except OSError:
            pass
        log.info(f"Generazione del podcast (al massimo {cfg.PODCAST_TIMEOUT_MAIL // 60} minuti)...")
        inizio = time.time()
        try:
            subprocess.run([sys.executable, script, "genera", "--archivio", cfg.PODCAST_ARCHIVIO]
                           + (["--copione", copione_file] if copione_file else []),
                           cwd=cfg.DIR_BASE, timeout=cfg.PODCAST_TIMEOUT_MAIL, check=False)
        except subprocess.TimeoutExpired:
            log.warning(f"Podcast interrotto dopo {cfg.PODCAST_TIMEOUT_MAIL // 60} minuti: "
                        "la newsletter parte senza")
            return None
        try:
            with open(cfg.PODCAST_ESITO, encoding="utf-8") as f:
                esito = json.load(f)
        except Exception:
            esito = {}
        file = {k: esito[k] for k in ("mp4", "mp3") if esito.get(k) and os.path.exists(esito[k])}
        if esito.get("ok") and file:
            log.info(f"Podcast pronto in {(time.time() - inizio) / 60:.0f} minuti: "
                     + ", ".join(file.values()))
            return file
        log.warning(f"Podcast non generato ({esito.get('errore') or 'esito mancante'}): "
                    "la newsletter parte senza")
    except Exception as e:
        log.warning(f"Podcast non generato ({e}): la newsletter parte senza")
    return None


def allegato_podcast(podcast, altri_mb=0.0):
    """Il file del podcast da allegare alla mail: il primo di cfg.PODCAST_MAIL_ALLEGATI (prima il
    video, poi l'MP3) che sta entro cfg.MAIL_MAX_MB e che, con gli altri allegati (le schede PNG,
    `altri_mb`), resta entro cfg.MAIL_TOTALE_MAX_MB. Col video le schede non si allegano
    (cfg.MAIL_SCHEDE_NEL_VIDEO), quindi non contano. None se non ce n'e'."""
    for tipo in cfg.PODCAST_MAIL_ALLEGATI if podcast else []:
        p = podcast.get(tipo)
        if not p:
            continue
        mb = os.path.getsize(p) / 1e6
        altri = 0.0 if tipo == "mp4" and cfg.MAIL_SCHEDE_NEL_VIDEO else altri_mb   # il video sostituisce le schede
        if mb <= cfg.MAIL_MAX_MB and mb + altri <= cfg.MAIL_TOTALE_MAX_MB:
            return p
        log.warning(f"Podcast {tipo} non allegabile: {mb:.1f} MB (+ {altri:.1f} MB di schede), "
                    f"massimo {cfg.MAIL_MAX_MB} MB per il podcast e {cfg.MAIL_TOTALE_MAX_MB} in tutto")
    return None


def build_html(articoli, corsi=None, podcast_allegato=None):
    wl = numero_settimana()
    blocco_corsi = avvisi.html_corsi(corsi, cfg.COLOR_ACCENT, anteprima_locale=cfg.DRY_RUN)
    arts_html = ""
    for i, a in enumerate(articoli):
        doi_link = (
            f'&nbsp;|&nbsp;<a href="https://doi.org/{esc(a["doi"])}" '
            f'style="font-family:monospace;font-size:11px;color:#0a4d68;text-decoration:none;">&#x2197; DOI</a>'
        ) if a.get("doi") else ""
        meta_tipo = cfg.TIPI_ARTICOLO.get(a.get("tipo") or "")
        badge_html = (
            f'<span style="font-family:monospace;font-size:9px;font-weight:700;'
            f'letter-spacing:1px;text-transform:uppercase;color:#ffffff;'
            f'background:{meta_tipo["colore"]};padding:3px 7px;border-radius:3px;'
            f'margin-left:10px;">{esc(meta_tipo["label"])}</span>'
        ) if meta_tipo else ""
        limite_txt = (a.get("limite") or "").strip()
        limite_html = "" if (not limite_txt or limite_txt == cfg.LIMITE_NON_DESUMIBILE) else f"""
            <div style="font-family:Georgia,serif;font-size:12.5px;color:#6f6152;
                        line-height:1.55;margin:0 0 12px;padding:9px 14px;
                        background:#fbf9f4;border-left:3px solid #c9bda6;">
              <span style="font-family:monospace;font-size:9px;letter-spacing:1.5px;
                           text-transform:uppercase;color:#a08c6b;">Limite</span><br/>
              {esc(limite_txt)}
            </div>"""
        sintesi_html = ""
        if a.get("sintesi_it"):
            rilevanza_html = (
                f'<br/><strong style="color:{cfg.COLOR_ACCENT};">{esc(a["rilevanza"])}</strong>'
                if a.get("rilevanza") else ""
            )
            sintesi_html = f"""
            <div style="background:#f7f4ef;border-left:3px solid {cfg.COLOR_ACCENT};
                        padding:12px 16px;font-family:Georgia,serif;font-size:14px;
                        color:#2a2a2a;line-height:1.6;margin-bottom:12px;">
              {esc(a['sintesi_it'])}{rilevanza_html}
            </div>"""
        abstract_html = ""
        if a.get("abstract"):
            abstract_html = f"""
            <details style="margin-bottom:10px;">
              <summary style="font-family:monospace;font-size:10px;color:#0a4d68;
                             cursor:pointer;letter-spacing:1px;text-transform:uppercase;
                             list-style:none;">&#x25B8; Abstract originale (EN)</summary>
              <p style="font-family:Georgia,serif;font-size:12px;color:#666;
                        line-height:1.65;margin-top:8px;padding:10px 12px;
                        background:#fafafa;border:1px solid #eee;">{esc(a['abstract'])}</p>
            </details>"""
        arts_html += f"""
        <tr>
          <td style="padding:28px 32px 24px;border-bottom:1px solid #e8e3db;">
            <div style="margin-bottom:10px;">
              <span style="font-family:monospace;font-size:12px;color:{cfg.COLOR_ACCENT};font-weight:700;">{str(i+1).zfill(2)}</span>
              <span style="font-family:monospace;font-size:11px;color:#aaa;margin-left:8px;">{esc(a['rivista'])} &middot; {esc(a['data'])}</span>{badge_html}
            </div>
            <a href="{esc(a['url'])}" style="font-family:Georgia,serif;font-size:19px;font-weight:700;
                                        color:#1a1a1a;text-decoration:none;line-height:1.35;
                                        display:block;margin-bottom:6px;">{esc(a['titolo'])}</a>
            <div style="font-family:monospace;font-size:12px;color:#999;font-style:italic;margin-bottom:14px;">{esc(a['autori'])}</div>
            {sintesi_html}
            {limite_html}
            {abstract_html}
            <div>
              <a href="{esc(a['url'])}" style="font-family:monospace;font-size:11px;color:#0a4d68;text-decoration:none;">&#x2197; PubMed {esc(a['pmid'])}</a>
              {doi_link}
            </div>
          </td>
        </tr>"""
    loghi = [l for l in getattr(cfg, "LOGHI", []) if l.get("url")]
    h = getattr(cfg, "LOGO_ALTEZZA", 100)
    logo_html = (
        '<table cellpadding="0" cellspacing="0" border="0" style="margin-bottom:14px;"><tr>'
        '<td style="background:#ffffff;padding:6px 10px;border-radius:6px;">'
        + "".join(
            f'<img src="{esc(l["url"])}" alt="{esc(l.get("alt", ""))}" height="{h}" '
            f'style="display:inline-block;height:{h}px;width:auto;border:0;vertical-align:middle;'
            f'{"margin-left:16px;" if k else ""}" />'
            for k, l in enumerate(loghi))
        + '</td></tr></table>'
    ) if loghi else ""
    _nomi = [r["nlmta"] for r in cfg.RIVISTE]
    credito = getattr(cfg, "PODCAST_MUSICA_CREDITO", "") if podcast_allegato and os.path.exists(
        getattr(cfg, "PODCAST_MUSICA", "") or "") else ""
    riga_auguri = (
        f'<tr><td style="background:{cfg.AUGURI_COLORE};padding:16px 32px;text-align:center;'
        f'font-family:Georgia,serif;font-size:18px;font-weight:700;line-height:1.4;color:#ffffff;">'
        f'{esc(cfg.AUGURI)}</td></tr>'
    ) if cfg.AUGURI else ""
    if cfg.AUGURI_GIF:      # la GIF sta nel repository: non pesa sugli allegati
        riga_auguri = (
            f'<tr><td style="padding:0;line-height:0;"><img src="{esc(cfg.URL_RAW_REPO + cfg.AUGURI_GIF)}" '
            f'alt="{esc(cfg.AUGURI)}" width="640" style="display:block;width:100%;height:auto;border:0;" /></td></tr>'
        ) + riga_auguri
    riga_podcast = (
        f'      <tr><td style="background:#e8f3f6;padding:14px 32px;border-bottom:1px solid #cfe3ea;">'
        f'<span style="font-family:monospace;font-size:10px;font-weight:700;letter-spacing:2px;'
        f'color:{cfg.COLOR_ACCENT};text-transform:uppercase;">Podcast</span>'
        f'<span style="font-family:Georgia,serif;font-size:15px;color:#2a2a2a;"> &nbsp;'
        f'{"un articolo" if len(articoli) == 1 else f"{len(articoli)} articoli"} da ascoltare: '
        f'{"il video è in allegato" if str(podcast_allegato).endswith(".mp4") else "lo trovi in allegato"}, '
        f'<em>{esc(os.path.basename(podcast_allegato))}</em>.</span>'
        + (f'<br/><span style="font-family:monospace;font-size:10px;color:#889;">{esc(credito)}</span>'
           if credito else "")
        + '</td></tr>'
    ) if podcast_allegato else ""
    riviste_str = " &middot; ".join(_nomi[:6])
    if len(_nomi) > 6:
        riviste_str += f" &middot; e altre {len(_nomi) - 6}"
    return f"""<!DOCTYPE html>
<html lang="it">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>{esc(cfg.NOME_NEWSLETTER)}</title></head>
<body style="margin:0;padding:0;background:#f0ebe3;">
<table width="100%" cellpadding="0" cellspacing="0" bgcolor="#f0ebe3">
  <tr><td align="center" style="padding:32px 16px;">
    <table width="640" cellpadding="0" cellspacing="0" style="max-width:640px;width:100%;">
      {riga_auguri}
      <tr>
        <td style="background:{cfg.COLOR_DARK};padding:0;">
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr><td style="background:{cfg.COLOR_ACCENT};height:4px;"></td></tr>
            <tr>
              <td style="padding:28px 32px 24px;">
                {logo_html}
                <div style="font-family:monospace;font-size:10px;color:#777;letter-spacing:3px;text-transform:uppercase;margin-bottom:8px;">
                  {esc(cfg.NOME_SERVIZIO)}
                </div>
                <h1 style="font-family:Georgia,serif;font-size:32px;color:#ffffff;margin:0 0 6px;font-weight:700;letter-spacing:-0.5px;">
                  POCUS<br/>
                  <em style="color:{cfg.COLOR_ACCENT};font-style:italic;">Weekly Digest a cura di Francesco Panero</em>
                </h1>
                <div style="font-family:monospace;font-size:11px;color:#666;">
                  Settimana {wl['settimana']} &middot; {wl['giorno']} {wl['mese']} {wl['anno']} &middot; {len(articoli)} articoli
                </div>
              </td>
              <td style="padding:28px 32px 24px;text-align:right;vertical-align:top;">
                <div style="font-family:monospace;font-size:52px;font-weight:700;color:#2a2a2a;letter-spacing:-3px;line-height:1;">
                  {str(wl['settimana']).zfill(2)}
                </div>
                <div style="font-family:monospace;font-size:10px;color:#555;letter-spacing:3px;">WEEK</div>
              </td>
            </tr>
          </table>
        </td>
      </tr>
      <tr>
        <td style="background:#f7f4ef;padding:12px 32px;border-bottom:2px solid {cfg.COLOR_DARK};">
          <span style="font-family:monospace;font-size:10px;color:#888;letter-spacing:1px;">{riviste_str}</span>
        </td>
      </tr>
      {riga_podcast}
      {blocco_corsi}
      <tr><td style="background:#ffffff;"><table width="100%" cellpadding="0" cellspacing="0">{arts_html}</table></td></tr>
      <tr>
        <td style="background:{cfg.COLOR_DARK};padding:22px 32px;">
          <p style="font-family:monospace;font-size:10px;color:#555;margin:0;line-height:1.8;">
            Generato con {esc(cfg.ANTHROPIC_MODEL)} (Anthropic) a cura di Francesco Panero &middot; Fonte dati: PubMed RSS feeds<br/>
            Le sintesi sono prodotte da AI e devono essere verificate prima dell'applicazione clinica.<br/>
            Per cancellarsi rispondere con oggetto UNSUBSCRIBE.
          </p>
        </td>
      </tr>
    </table>
  </td></tr>
</table></body></html>"""


def _smtp_apri(tentativo):
    """Connessione a Gmail: porta 465 (SSL) al 1o e 3o tentativo, 587 (STARTTLS) al 2o, nel caso sia
    la 465 a essere bloccata. Restituisce il server (da usare con 'with')."""
    if tentativo % 2 == 1:
        s = smtplib.SMTP("smtp.gmail.com", 587, timeout=60)
        s.ehlo()
        s.starttls()
        s.ehlo()
        return s
    return smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60)


def invia_email(oggetto, html_body, destinatari, allegati=None, media=None):
    """Spedisce la newsletter (Bcc) con le schede PNG e, se c'e', il podcast (`media`, MP4 o MP3)."""
    if not cfg.GMAIL_USER or not cfg.GMAIL_APP_PASSWORD:
        # Senza credenziali Gmail chiude la connessione al login ("Connection unexpectedly closed"):
        # meglio dire subito cosa manca che far sembrare un blocco di Google.
        mancanti = [n for n, v in (("GMAIL_USER_POCUS", cfg.GMAIL_USER),
                                   ("GMAIL_APP_PASSWORD", cfg.GMAIL_APP_PASSWORD)) if not v]
        log.error(f"Invio impossibile: nell'ambiente del workflow manca {', '.join(mancanti)}")
        return False

    # "mixed" contiene l'alternative (testo + HTML) piu' gli allegati PNG.
    msg = MIMEMultipart("mixed")
    msg["Subject"] = oggetto
    msg["From"]    = f"POCUS Weekly Digest <{cfg.GMAIL_USER}>"
    # Destinatari in Bcc: nessuno vede gli indirizzi degli altri.
    msg["To"]      = cfg.GMAIL_USER
    msg["Bcc"]     = ", ".join(destinatari)

    corpo = MIMEMultipart("alternative")
    corpo.attach(MIMEText(f"POCUS Weekly Digest — {oggetto}\nApri in HTML.", "plain", "utf-8"))
    corpo.attach(MIMEText(html_body, "html", "utf-8"))
    msg.attach(corpo)

    for percorso in allegati or []:
        try:
            with open(percorso, "rb") as f:
                img = MIMEImage(f.read(), _subtype="png")
            img.add_header("Content-Disposition", "attachment",
                           filename=os.path.basename(percorso))
            msg.attach(img)
        except Exception as e:
            log.warning(f"Allegato saltato ({percorso}): {e}")

    if media:
        try:
            with open(media, "rb") as f:
                dati = f.read()
            if media.endswith(".mp4"):
                parte = MIMEBase("video", "mp4")
                parte.set_payload(dati)
                encoders.encode_base64(parte)
            else:
                parte = MIMEAudio(dati, _subtype="mpeg")
            parte.add_header("Content-Disposition", "attachment", filename=os.path.basename(media))
            msg.attach(parte)
        except Exception as e:
            log.warning(f"Podcast non allegato ({media}): {e}")
            media = None

    pause = list(getattr(cfg, "SMTP_PAUSE_S", ()))
    for tentativo in range(len(pause) + 1):
        porta = "587/STARTTLS" if tentativo % 2 else "465/SSL"
        fase = "connessione"
        try:
            with _smtp_apri(tentativo) as server:
                fase = "accesso"
                server.login(cfg.GMAIL_USER, cfg.GMAIL_APP_PASSWORD)
                fase = "invio"
                server.send_message(msg)
            log.info(f"Email inviata via SMTP a {len(destinatari)} destinatari (Bcc), "
                     f"{len(allegati or [])} immagini allegate"
                     + (f", podcast {os.path.basename(media)} allegato" if media else "")
                     + (f" (al tentativo {tentativo + 1})" if tentativo else ""))
            return True
        except (smtplib.SMTPServerDisconnected, ConnectionError, TimeoutError) as e:
            # Gmail ha chiuso la connessione (limite, controllo di sicurezza): si riprova dopo una pausa
            if tentativo >= len(pause):
                log.error(f"Invio SMTP fallito ({porta}, fase: {fase}): {e}")
                return False
            log.warning(f"Invio SMTP ({porta}, fase: {fase}): {e} - riprovo tra {pause[tentativo]} s")
            time.sleep(pause[tentativo])
        except Exception as e:
            log.error(f"Invio SMTP fallito ({porta}, fase: {fase}): {e}")
            return False
    return False


def rinvia_email(articoli, wl):
    """Rimanda SOLO la mail di una corsa gia' fatta (ripubblica.py, voce 'email'), con gli articoli e
    il podcast di quella corsa: niente Claude o Gemini, niente Telegram o social. Va usata solo se la
    mail e' fallita: ai destinatari arriva di nuovo. Con DRY_RUN prepara l'anteprima senza spedire.
    True se la mail e' partita."""
    corsi = avvisi.carica_corsi("pocus", base_url=cfg.URL_RAW_REPO)
    immagini = sorted(pathlib.Path(cfg.IMG_DIR).glob(f"digest-s{str(wl['settimana']).zfill(2)}-*.png"))
    immagini = [str(x) for x in immagini]
    try:
        with open(cfg.PODCAST_ESITO, encoding="utf-8") as f:
            esito = json.load(f)
    except Exception:
        esito = {}
    podcast = {k: esito[k] for k in ("mp4", "mp3") if esito.get(k) and os.path.exists(esito[k])} \
        if esito.get("ok") else None
    schede_mb = sum(os.path.getsize(p) for p in immagini if os.path.exists(p)) / 1e6
    media = allegato_podcast(podcast, altri_mb=schede_mb)
    allegati_mail = [] if (media or "").endswith(".mp4") and cfg.MAIL_SCHEDE_NEL_VIDEO else immagini
    html_body = build_html(articoli, corsi, podcast_allegato=media)
    oggetto = f"POCUS Weekly Digest — Settimana {wl['settimana']}/{wl['anno']}"
    if cfg.DRY_RUN:
        with open(cfg.DRY_RUN_FILE, "w", encoding="utf-8") as f:
            f.write(html_body)
        log.info(f"Email (prova a vuoto): anteprima in {cfg.DRY_RUN_FILE}, podcast "
                 f"{os.path.basename(media) if media else 'nessuno'}")
        return True
    destinatari = carica_destinatari()
    log.info(f"Email: rimando la newsletter della settimana {wl['settimana']}/{wl['anno']} a "
             f"{len(destinatari)} destinatari")
    ok = invia_email(oggetto, html_body, destinatari, allegati=allegati_mail, media=media)
    if not ok and media:
        log.warning("Invio con il podcast fallito: riprovo senza allegato")
        ok = invia_email(oggetto, build_html(articoli, corsi), destinatari, allegati=immagini)
    log.info("=== Email: OK ===" if ok else "=== Email: FALLITO ===")
    return ok

def telegram_send_message(bot_token, chat_id, text, parse_mode="HTML"):
    """Invia un singolo messaggio Telegram (max 4096 caratteri)."""
    payload = json.dumps({
        "chat_id":    chat_id,
        "text":       text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            resp = json.loads(r.read().decode("utf-8"))
        if not resp.get("ok"):
            log.error(f"Telegram API errore: {resp}")
            return False
        return True
    except Exception as e:
        log.error(f"Telegram invio fallito: {e}")
        return False


def build_telegram_header(articoli):
    """Crea il messaggio di intestazione per Telegram."""
    wl = numero_settimana()
    auguri = f"{cfg.AUGURI_EMOJI} <b>{esc(cfg.AUGURI)}</b>\n\n" if cfg.AUGURI else ""
    return (
        f"{auguri}"
        f"📡 <b>POCUS Weekly Digest</b>\n"
        f"Settimana {wl['settimana']} · {wl['giorno']} {wl['mese']} {wl['anno']}\n"
        f"<i>{esc(cfg.NOME_SERVIZIO)}</i>\n\n"
        f"🔬 {len(articoli)} articoli selezionati questa settimana\n"
        f"{'━' * 30}"
    )


def build_telegram_articolo(i, art):
    """Crea il messaggio Telegram per un singolo articolo.
    NB: parse_mode=HTML richiede l'escape di <, > e & nei testi dinamici,
    altrimenti l'API rifiuta il messaggio."""
    parti = []
    meta = cfg.TIPI_ARTICOLO.get(art.get("tipo") or "")
    badge = f" · {meta['label'].upper()}" if meta else ""
    parti.append(f"<b>{i}. {esc(art['titolo'])}</b>")
    parti.append(f"<i>{esc(art['rivista'])} · {esc(art['data'])}{esc(badge)}</i>")
    if art.get("autori"):
        parti.append(f"👤 {esc(art['autori'])}")
    parti.append("")
    if art.get("sintesi_it"):
        parti.append(f"{esc(art['sintesi_it'])}")
    if art.get("rilevanza"):
        parti.append(f"\n🎯 <b>Rilevanza:</b> {esc(art['rilevanza'])}")
    limite = (art.get("limite") or "").strip()
    if limite and limite != cfg.LIMITE_NON_DESUMIBILE:
        parti.append(f"⚠️ <b>Limite:</b> {esc(limite)}")
    parti.append("")
    link_pm = f'<a href="{esc(art["url"])}">PubMed {esc(art["pmid"])}</a>'
    if art.get("doi"):
        link_doi = f' · <a href="https://doi.org/{esc(art["doi"])}">DOI</a>'
    else:
        link_doi = ""
    parti.append(f"🔗 {link_pm}{link_doi}")
    return "\n".join(parti)


def build_telegram_footer():
    """Crea il messaggio di chiusura per Telegram."""
    return (
        f"{'━' * 30}\n"
        f"📬 <a href=\"{cfg.NEWSLETTER_PAGE_URL}\">Iscriviti alla newsletter via email</a>\n"
        f"🤖 Sintesi generate con Claude (Anthropic) · Fonte: PubMed\n"
        f"⚠️ Le sintesi AI devono essere verificate prima dell'uso clinico."
    )


def invia_podcast_telegram(podcast, wl, n_articoli):
    """Il podcast anche sul canale Telegram, dopo i messaggi della newsletter (telegram_podcast.py).
    Mai bloccante. message_id o None."""
    try:
        if not podcast or not getattr(cfg, "TELEGRAM_PODCAST", True):
            return None
        articoli = "Un articolo" if n_articoli == 1 else f"{n_articoli} articoli"
        testo = cfg.TELEGRAM_PODCAST_TESTO.format(settimana=wl["settimana"], anno=wl["anno"], articoli=articoli)
        credito = getattr(cfg, "PODCAST_MUSICA_CREDITO", "")
        if credito and os.path.exists(getattr(cfg, "PODCAST_MUSICA", "") or ""):
            testo += f"\n<i>{esc(credito)}</i>"
        return telegram_podcast.invia_podcast(podcast, testo,
                                              titolo=f"{cfg.PODCAST_TITOLO} {wl['settimana']}/{wl['anno']}")
    except Exception as e:
        log.error(f"Telegram: podcast non inviato ({e})")
        return None


def invia_telegram(articoli, corsi=None):
    """Invia la newsletter completa su Telegram come serie di messaggi."""
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id   = os.environ.get("TELEGRAM_CHAT_ID", "")

    if not bot_token or not chat_id:
        log.warning("TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID mancanti — salto invio Telegram")
        return False

    successi = 0
    auguri_gif.invia_telegram(bot_token, chat_id, cfg)      # solo nel periodo degli auguri

    # 1. Intestazione
    header = build_telegram_header(articoli)
    if telegram_send_message(bot_token, chat_id, header):
        successi += 1
    time.sleep(1)

    # 1b. Avviso corsi (se ce ne sono, con locandina), subito dopo l'intestazione
    n_corsi = len(corsi or [])
    if n_corsi:
        ok_corsi, _ = avvisi.invia_telegram(
            bot_token, chat_id, corsi,
            lambda testo: telegram_send_message(bot_token, chat_id, testo))
        successi += ok_corsi

    # 2. Un messaggio per articolo
    for i, art in enumerate(articoli, 1):
        msg = build_telegram_articolo(i, art)
        if len(msg) > 4096:
            msg = msg[:4090] + "\n…"
        if telegram_send_message(bot_token, chat_id, msg):
            successi += 1
        time.sleep(1)

    # 3. Footer
    footer = build_telegram_footer()
    if telegram_send_message(bot_token, chat_id, footer):
        successi += 1

    totale = len(articoli) + 2 + n_corsi
    log.info(f"Telegram: inviati {successi}/{totale} messaggi al canale")
    return successi == totale


def main():
    cfg.valida_config()
    wl = numero_settimana()
    log.info(f"=== POCUS Weekly Digest — settimana {wl['settimana']}/{wl['anno']} ===")

    if cfg.DRY_RUN:
        log.warning("=== MODALITA' DRY RUN ATTIVA: nessun invio ===")
        destinatari = []
    elif cfg.SOLO_PODCAST:
        destinatari = [cfg.SOLO_PODCAST_A or cfg.GMAIL_USER]
        log.warning("=== MODALITA' SOLO PODCAST: la mail col podcast va solo a "
                    f"{'AVVISI_EMAIL' if cfg.SOLO_PODCAST_A else 'GMAIL_USER'}, niente iscritti, Telegram o social ===")
    else:
        destinatari = carica_destinatari()
        log.info(f"=== Destinatari: {len(destinatari)} ===")

    candidati = raccogli_candidati(giorni=cfg.GIORNI_RICERCA)

    if not candidati and cfg.ESTENDI_RICERCA:
        log.warning(f"Nessun candidato in {cfg.GIORNI_RICERCA} giorni: "
                    f"estendo a {cfg.GIORNI_RICERCA_ESTESO} giorni")
        candidati = raccogli_candidati(giorni=cfg.GIORNI_RICERCA_ESTESO)

    if not candidati:
        log.error("Nessun candidato POCUS nel periodo configurato")
        return False

    selezionati = filtra_top_articoli(candidati)
    log.info(f"Selezionati {len(selezionati)} articoli finali")

    if not selezionati:
        log.error("Filtro non ha selezionato nessun articolo")
        return False

    selezionati = sintetizza_articoli(selezionati)

    # Una newsletter senza sintesi in italiano non va spedita: meglio un run rosso,
    # che si nota e si indaga, di un digest svuotato che erode la fiducia dei lettori.
    con_sintesi = [a for a in selezionati if a.get("sintesi_it")]
    if len(con_sintesi) < cfg.MINIMO_ARTICOLI:
        log.error(
            f"Solo {len(con_sintesi)}/{len(selezionati)} articoli hanno una sintesi "
            f"(minimo {cfg.MINIMO_ARTICOLI}): INVIO ANNULLATO. "
            "Controllare gli errori API qui sopra."
        )
        return False
    selezionati = registra_controlli(con_sintesi)
    salva_archivio(wl, selezionati)

    log.info("Generazione schede PNG...")
    immagini = genera_immagini(selezionati)

    corsi = avvisi.carica_corsi("pocus", base_url=cfg.URL_RAW_REPO)
    if corsi:
        log.info("Avvisi corsi: " + "; ".join(f"{c['titolo'][:50]} ({avvisi.data_leggibile(c)})" for c in corsi))
    # Il podcast si genera prima della mail e parte allegato; nelle prove solo-Instagram e
    # solo-Facebook non serve.
    podcast = None if (cfg.SOLO_INSTAGRAM or cfg.SOLO_FACEBOOK) else genera_podcast(selezionati, wl)
    schede_mb = sum(os.path.getsize(p) for p in immagini if os.path.exists(p)) / 1e6
    media = allegato_podcast(podcast, altri_mb=schede_mb)
    # Mail piu' leggera: col video del podcast le schede PNG non si allegano (scorrono nel video);
    # con l'MP3, o senza podcast, si allegano come sempre.
    allegati_mail = [] if (media or "").endswith(".mp4") and cfg.MAIL_SCHEDE_NEL_VIDEO else immagini
    html_body = build_html(selezionati, corsi, podcast_allegato=media)
    oggetto = f"POCUS Weekly Digest — Settimana {wl['settimana']}/{wl['anno']}"

    if cfg.DRY_RUN:
        with open(cfg.DRY_RUN_FILE, "w", encoding="utf-8") as f:
            f.write(html_body)
        log.info("=== DRY RUN: nessun invio, ne' email ne' Telegram ===")
        log.info(f"Anteprima HTML scritta in {cfg.DRY_RUN_FILE}")
        log.info(f"Schede PNG in {cfg.IMG_DIR}/: {len(immagini)}")
        with open("post_facebook.txt", "w", encoding="utf-8") as f:
            if cfg.FB_UN_POST_AL_GIORNO:
                slot = prossimi_slot_feriali(len(selezionati))
                for k, (a, quando) in enumerate(zip(selezionati, slot), 1):
                    f.write(f"{'=' * 70}\nPOST {k}/{len(selezionati)} — "
                            f"programmato per {quando.strftime('%A %d/%m alle %H:%M')}\n"
                            f"immagine: digest-s{str(wl['settimana']).zfill(2)}-"
                            f"{str(k).zfill(2)}.png\n{'=' * 70}\n\n")
                    f.write(testo_post_articolo(a, k, len(selezionati), wl))
                    f.write("\n\n")
                log.info(f"Didascalie Facebook ({len(selezionati)} post) in post_facebook.txt")
            else:
                f.write(testo_post_facebook(selezionati, wl))
                log.info("Didascalia Facebook (post unico) in post_facebook.txt")
        if corsi:
            with open("post_facebook.txt", "a", encoding="utf-8") as f:
                for c, quando in zip(corsi, prossimi_slot_corsi(len(corsi))):
                    img = c.get("immagine_file") or c.get("immagine_url") or "nessuna"
                    f.write(f"{'=' * 70}\nPOST CORSO — programmato per "
                            f"{quando.strftime('%A %d/%m alle %H:%M')}\n"
                            f"locandina: {img}\n{'=' * 70}\n\n"
                            f"{avvisi.testo_facebook(c)}\n\n")
            log.info(f"Avvisi corsi ({len(corsi)}) in post_facebook.txt")
        scrivi_post_gruppo(None, selezionati[0], wl,
                           link="[link disponibile dopo la pubblicazione]")
        log.info("--- SELEZIONE FINALE ---")
        for i, a in enumerate(selezionati, 1):
            tipi = ", ".join(a.get("pubtypes") or []) or "tipo n/d"
            log.info(f"  {i:02d}. [{a['pmid']}] {a['rivista']} "
                     f"({cfg.ETICHETTA_GRUPPO.get(a.get('gruppo'), '?')}) - {tipi}")
            log.info(f"      {a['titolo'][:120]}")
            log.info(f"      badge: {a.get('tipo') or 'nessuno'}")
            log.info(f"      rilevanza: {(a.get('rilevanza') or '')[:160]}")
            log.info(f"      limite: {(a.get('limite') or '')[:160]}")
        pubblica_instagram(selezionati, immagini, wl, dry_run=True)
        log.info("Podcast da allegare: " + (media or "nessuno (la mail partirebbe senza)"))
        log.info("=== OK (dry run) ===")
        return True

    if cfg.SOLO_PODCAST:
        if not media:
            log.error("Solo podcast: podcast non generato (vedi le righe 'Podcast' e 'Gemini')")
            return False
        ok = invia_email(f"[Prova podcast] {oggetto}", html_body, destinatari, allegati=allegati_mail, media=media)
        log.info("=== Solo podcast: mail di prova inviata ===" if ok else
                 "=== Solo podcast: mail di prova NON inviata ===")
        return ok

    if cfg.SOLO_INSTAGRAM:
        log.warning("=== MODALITA' SOLO INSTAGRAM (prova): nessuna email, Telegram o Facebook ===")
        post = pubblica_instagram(selezionati, immagini, wl)
        log.info("=== Instagram: carosello OK ===" if post else
                 "=== Instagram: carosello NON pubblicato (vedi le righe 'Instagram:') ===")
        return bool(post)

    if cfg.SOLO_FACEBOOK:
        log.warning("=== MODALITA' SOLO FACEBOOK: nessuna email, nessun Telegram ===")
        ok_email = True
    else:
        ok_email = invia_email(oggetto, html_body, destinatari, allegati=allegati_mail, media=media)
        if not ok_email and media:
            # Meglio la newsletter senza podcast che nessuna newsletter (allegato troppo pesante, ecc.).
            log.warning("Invio con il podcast fallito: riprovo senza allegato")
            ok_email = invia_email(oggetto, build_html(selezionati, corsi), destinatari, allegati=immagini)
    ok_telegram = True if cfg.SOLO_FACEBOOK else invia_telegram(selezionati, corsi)
    if not cfg.SOLO_FACEBOOK:
        invia_podcast_telegram(podcast, wl, len(selezionati))

    # Facebook per ultimo: un errore qui non deve invalidare invii gia' riusciti.
    pubblica_facebook(immagini, selezionati, wl)
    try:
        pubblica_facebook_corsi(corsi)
    except Exception as e:
        log.error(f"Post Facebook dei corsi non programmati: {e}")
    if not cfg.SOLO_FACEBOOK:
        pubblica_instagram(selezionati, immagini, wl)

    log.info("=== Email: OK ===" if ok_email else "=== Email: FALLITO ===")
    log.info("=== Telegram: OK ===" if ok_telegram
             else "=== Telegram: FALLITO o non configurato ===")
    return ok_email



if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
