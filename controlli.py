"""Controllo automatico delle sintesi, senza chiamate API (costo zero). Portato da newsletter-ps
(config.controlla_lint) e adattato ai testi di ecografia.

Non ferma e non riscrive nulla: i problemi finiscono nel log e nell'archivio della settimana
(campo "lint"). E' un aiuto alla rilettura, non una validazione clinica del testo."""
import re

PAROLE_SINTESI       = (90, 120)   # intervallo chiesto dal prompt, estremi inclusi
TOLLERANZA_PAROLE    = 5           # 89 o 122 parole non meritano una segnalazione
MAX_PAROLE_RILEVANZA = 30
MAX_PAROLE_LIMITE    = 25
NUMERI_MIN_CIFRE     = 2           # gli interi di una cifra non si controllano
NUMERI_AMMESSI       = {"95"}      # "IC al 95%" anche se l'abstract non lo scrive

_ACCENTATE = (
    "qualita|mortalita|morbilita|attivita|possibilita|probabilita|severita|disponibilita|"
    "capacita|complessita|sensibilita|specificita|variabilita|funzionalita|tossicita|velocita|"
    "comorbilita|fragilita|difficolta|opportunita|validita|utilita|gravita|novita|"
    "eterogeneita|generalizzabilita|ecogenicita|riproducibilita|fattibilita"
)
_REGOLE = [(re.compile(p, re.IGNORECASE), msg) for p, msg in (
    # Esclusi "po'" e le velocita' del Doppler tissutale: E/e', a', s', e' settale/laterale...
    (r"(?<![/\w])(?!(?:po|a|s)')(?!e'\s+(?:settal|lateral|medi|mitral|<|>|=|\d))"
     r"[A-Za-zÀ-ÿ]+'(?=\s|[.,;:)]|$)",
     "apostrofo al posto dell'accento (e', piu', qualita'...)"),
    (r"\b(?:piu|perche|poiche|affinche|cosi|gia|puo|cioe|nonche|benche|finche)\b(?!')",
     "accento mancante"),
    (r"\b(?:" + _ACCENTATE + r")\b(?!')", "accento mancante sulla vocale finale"),
    (r"\bsever[oaie]\b", "falso amico: severe = grave"),
    (r"\bevidenza\b", "falso amico: evidence = prove/evidenze"),
    (r"\bconsistent[ei]\b", "falso amico: consistent = coerente/costante"),
    (r"\beventualmente\b", "falso amico: eventually = infine"),
    (r"\bcompliance\b", "usa 'aderenza'"),
    (r"\bpre(?:isto|sto)spedalier\w*", "refuso: si scrive 'preospedaliero'"),
    (r"(?<!statisticamente )(?<!clinicamente )\bsignificativ(?:o|a|i|e|amente)\b",
     "'significativo' da solo: usa 'statisticamente significativo' o 'clinicamente rilevante'"),
    (r"\b(?:epinephrine|norepinephrine|acetaminophen|emergency department|ICU)\b",
     "termine inglese: usa quello italiano"),
    (r"\b(?:CT|MRI)\b", "sigla inglese: usa TC / RM"),
    (r"dipartimento di emergenza", "usa 'Pronto Soccorso (PS)'"),
)]
# Le citazioni fra apici ('gliding sign') sono ammesse dal prompt: non sono accenti sbagliati.
_RE_CITAZIONE = re.compile(r"(?<!\w)'[^'\n]{1,80}'(?!\w)")

# Il Lancet scrive i decimali con il punto in alto ("1·28"): va trattato come ".".
_PUNTI = "\u00b7\u2219\u22c5"
_RE_NUMERO = re.compile(rf"\d+(?:[.,{_PUNTI}]\d+)*")
# «0.748,0.803» (intervallo scritto senza spazio) sono numeri distinti, non uno solo.
_RE_DECIMALI_ATTACCATI = re.compile(rf"\d+[.{_PUNTI}]\d+(?:,\d+[.{_PUNTI}]\d+)+")
_UNITA = {p: n for n, p in enumerate(
    "one two three four five six seven eight nine".split(), 1)}
_DECINE = {p: n * 10 for n, p in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_DIECI = {p: n for n, p in enumerate(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), 10)}
_RE_LETTERE = re.compile(
    rf"\b(?:({'|'.join(_DECINE)})(?:[ -]({'|'.join(_UNITA)}))?|({'|'.join(_DIECI)}))\b", re.I)


def _canon(tok):
    # "12,450" (migliaia all'inglese) -> "12450"; "0,5" o "0,775" -> decimale
    if re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+", tok):
        return tok.replace(",", "")
    return re.sub(f"[,{_PUNTI}]", ".", tok)


def _token(testo):
    for tok in _RE_NUMERO.findall(testo or ""):
        yield from tok.split(",") if _RE_DECIMALI_ATTACCATI.fullmatch(tok) else [tok]


def _letture(tok):
    """In italiano «12.450» sono migliaia e «1,234» un decimale, al contrario dell'inglese."""
    letture = {_canon(tok), re.sub(f"[,{_PUNTI}]", ".", tok)}
    if re.fullmatch(r"[1-9]\d{0,2}(?:\.\d{3})+", tok):
        letture.add(tok.replace(".", ""))
    return letture


def _numeri_fonte(testo):
    """I numeri dell'abstract, compresi quelli in lettere («twelve», «eighty-seven») e le
    migliaia separate da uno spazio tipografico."""
    testo = re.sub(r"(?<=\d)[\u00a0\u2009\u202f](?=\d{3}\b)", "", testo or "")
    trovati = {_canon(t) for t in _token(testo)}
    for decina, unita, dieci in _RE_LETTERE.findall(testo):
        trovati.add(str(_DIECI[dieci.lower()] if dieci
                        else _DECINE[decina.lower()] + _UNITA.get(unita.lower(), 0)))
    return trovati


def numeri_non_verificati(testo, fonte):
    """Numeri della sintesi (decimali, o con almeno NUMERI_MIN_CIFRE cifre) assenti dalla fonte."""
    presenti, mancanti = _numeri_fonte(fonte), []
    for tok in _token(testo):
        c = _canon(tok)
        if c in NUMERI_AMMESSI or _letture(tok) & presenti:
            continue
        if "." not in c and len(c) < NUMERI_MIN_CIFRE:
            continue
        if c not in mancanti:
            mancanti.append(c)
    return mancanti


def controlla_sintesi(art):
    """Elenco dei problemi di una scheda (vuoto = tutto a posto)."""
    sintesi, rilevanza, limite = (art.get(k) or "" for k in ("sintesi_it", "rilevanza", "limite"))
    abstract = art.get("abstract") or ""
    problemi = []
    n, (lo, hi) = len(sintesi.split()), PAROLE_SINTESI
    if abstract and not lo - TOLLERANZA_PAROLE <= n <= hi + TOLLERANZA_PAROLE:     # senza abstract il prompt chiede una frase sola
        problemi.append(f"la sintesi ha {n} parole: deve averne da {lo} a {hi}")
    if len(rilevanza.split()) > MAX_PAROLE_RILEVANZA:
        problemi.append(f"la rilevanza supera {MAX_PAROLE_RILEVANZA} parole")
    if len(limite.split()) > MAX_PAROLE_LIMITE:
        problemi.append(f"il limite supera {MAX_PAROLE_LIMITE} parole")
    for campo, testo in (("sintesi", sintesi), ("rilevanza", rilevanza), ("limite", limite)):
        testo = _RE_CITAZIONE.sub(" ", testo.replace("’", "'"))
        for rx, msg in _REGOLE:
            for m in rx.finditer(testo):
                p = f'{campo}: "{m.group(0)}" - {msg}'
                if p not in problemi:
                    problemi.append(p)
    if abstract:
        dubbi = numeri_non_verificati(f"{sintesi} {rilevanza} {limite}",
                                      f"{art.get('titolo') or ''} {abstract}")
        if dubbi:
            problemi.append("numeri non presenti nell'abstract: " + ", ".join(dubbi))
    return problemi
