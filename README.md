# newsletter-pocus

## Selezione scientifica POCUS (aggiornamento)

Il digest usa ESearch per cercare POCUS in **tutta PubMed** (ultimi 7 giorni,
**EDAT** = data di indicizzazione), EFetch per acquisire gli abstract completi
e una classificazione clinica con Claude **obbligatoria su ogni candidato**.

Nessun articolo viene aggiunto per raggiungere il numero minimo o massimo.
Anche un solo articolo verificato puo' essere pubblicato. Se il filtro AI non
risponde, il digest non viene inviato e GitHub Actions segnala l'errore.

Test offline: `python -m unittest discover -s tests -v`.

### Nota privacy
Il repository pubblico include `subscribers.json` con email dei destinatari.
Migrare l'elenco su storage privato prima di rimuovere il file; serve anche
affrontare la cronologia Git, poiche' la cancellazione ordinaria lascia visibili
i dati nelle commit precedenti.

## Avvisi dei corsi

I corsi organizzati da Francesco Panero compaiono ogni settimana, finche' non sono passati:
in cima alla mail, in un messaggio Telegram subito dopo l'intestazione, e in un post Facebook programmato sulla Pagina (un corso al giorno, alle 12:30).
Si gestiscono dal file **`corsi.json`** (da GitHub: apri il file, matita, modifica,
*Commit changes*). Nessuna modifica al codice.

```json
{
  "corsi": [
    {
      "titolo": "Corso base di ecografia in emergenza-urgenza",
      "data_inizio": "2026-11-14",
      "data_fine": "2026-11-15",
      "ora": "9:00–17:00",
      "luogo": "Torino, Ospedale San Giovanni Bosco",
      "descrizione": "Due giornate con parte pratica su simulatori e modelli vivi.",
      "posti": "Massimo 20 partecipanti",
      "iscrizioni_fino": "2026-11-07",
      "link": "https://...",
      "newsletter": ["pocus", "niv"],
      "mostra_dal": "2026-10-01",
      "attivo": true
    }
  ]
}
```

- Obbligatori: `titolo` e `data_inizio` (formato `AAAA-MM-GG`). Tutto il resto e' facoltativo.
- `data_fine`: per i corsi di piu' giorni. L'avviso resta fino all'ultimo giorno incluso, poi sparisce da solo.
- `newsletter`: dove mostrarlo (`pocus`, `niv`); se manca, compare in entrambe.
- `ogni_settimane`: frequenza dell'avviso (es. `2` = a settimane alterne; se manca, ogni settimana). L'ultima uscita prima del corso lo annuncia sempre; con `mostra_dal` le settimane si contano da quella data.
- `mostra_dal`: non mostrarlo prima di quella data. `attivo: false`: sospende l'avviso senza cancellarlo.
- Al massimo **2 corsi** per uscita, i piu' vicini nel tempo.
- `immagine`: locandina del corso. Carica il file nella cartella `locandine/` (GitHub: *Add file > Upload files*) e scrivi `"immagine": "locandine/nome-file.jpg"`; in alternativa un URL `https://...`. Formati jpg, png, gif, massimo 5 MB (meglio sotto 1 MB). Compare in cima all'avviso nella mail (cliccabile se c'e' il `link`), come foto su Telegram e come foto nel post Facebook. Se il file manca o e' troppo grande l'avviso esce senza locandina.
- Un esempio completo e' in `corsi.esempio.json`.
- Se il file ha un errore, la newsletter parte lo stesso senza avvisi e il run di GitHub Actions mostra un avviso giallo ("Controlla corsi.json"). `python corsi.py` lo controlla in locale.

## Avvisi per email (errori e invii incompleti)

Alla fine di ogni run (`avviso.py`, ultimo passo del workflow) il log del run viene letto e, **solo se qualcosa è andato storto**, parte un'email a `AVVISI_EMAIL`. Se va tutto bene non arriva nulla. Conta come problema: il job fallito, le righe `ERROR` del log, e le righe `WARNING` che dicono che qualcosa non è uscito («non pubblicato», «fallito», «non programmato»...). I tentativi ripetuti («tentativo 1/3») non contano. Nell'email: le righe da guardare (senza token né indirizzi) e il link al run.

Serve il secret `AVVISI_EMAIL` (l'indirizzo che riceve gli avvisi; senza, l'avviso va all'indirizzo mittente della newsletter). Non partono nelle prove (`dry_run`, `solo_*`). Un avviso che non riesce a partire non fa mai fallire il run. `avviso.py` è una copia identica nei tre repo (EM, POCUS, NIV): se lo modifichi, modificalo in tutti e tre.

## Auguri a tempo

`AUGURI_TESTO` in `config.py` compare solo nelle uscite fra `AUGURI_DAL` e `AUGURI_AL` (giorni compresi,
ora di Roma), poi sparisce da solo: detto dalla voce del podcast in apertura e in chiusura, scritto sulla
copertina del video e sulla prima immagine di Instagram, in testa alla mail, al primo messaggio Telegram e
alle didascalie social. Per riusarlo basta cambiare testo e date; `AUGURI_TESTO = ""` lo spegne.

Periodi successivi in `AUGURI_ALTRI`: dall\'1 al 14 gennaio 2027 il testo è «Buon 2027…» con la GIF `auguri/capodanno.gif`, in testa alla mail, prima immagine del carosello, primi 3 secondi di Reel e video del podcast (`auguri_gif.py`, uguale nei tre repository) e, per POCUS e NIV, prima della newsletter su Telegram.

## Podcast (allegato alla mail)

Ogni mercoledì, prima della mail, si genera il podcast della settimana: una voce, come quelli di EM e NIV Weekly Digest. La durata segue il numero di articoli (POCUS esce con 1-5 articoli: circa 35-42 parole di commento per articolo, più saluto e chiusura). Parte **allegato alla mail degli iscritti** come video MP4 (copertina, le schede degli articoli che scorrono mentre se ne parla, sottotitoli; in coda la locandina del corso POCUS con l'invito a voce, la schermata della pagina di iscrizione per 5 secondi con «Vuoi ricevere la newsletter per mail? Registrati alla nostra pagina!» e i loghi), o come MP3 se il video supera `MAIL_MAX_MB` (15 MB) o se schede e podcast insieme superano `MAIL_TOTALE_MAX_MB` (17 MB). Nella mail compare la riga «Podcast».

- **Codice:** `podcast.py` è lo stesso file di newsletter-ps e Newsletter-NIV (copia identica in tutti e tre: se lo modifichi, modificalo ovunque). Testi e limiti nel blocco «PODCAST SETTIMANALE» di `config.py`: `PODCAST_INTRO`, `PODCAST_PROMPT` (copione sull'ecografia clinica), `PODCAST_PRONUNCIA_IT` e `PODCAST_GRAFIA_FONETICA` (POCUS, eFAST, VExUS, point-of-care…), `PODCAST_TITOLO`, `PODCAST_TEMA`.
- **Passi:** copione scritto da Claude e controllato (ogni numero deve stare nell'abstract o nella sintesi), voce Gemini TTS, verifica con Whisper, MP3 e video. Le schede del video sono quelle essenziali di Instagram. Controlli della voce come in NIV (note di regia lette, rumori, punteggio minimo).
- **Pulizia:** alla fine di ogni blocco `togli_fruscio_in_coda` azzera gli eventuali colpi di fruscio forti quanto la voce (solo negli ultimi 1,5 s del blocco; la durata non cambia).
- **Secret:** `GEMINI_API_KEY` (lo stesso di EM e NIV: la quota gratuita di Gemini si azzera ogni giorno e le tre newsletter escono in giorni diversi). Senza, o se qualcosa fallisce, la mail parte **senza** podcast e arriva l'avviso per email. Se l'invio con l'allegato fallisce, la mail si rispedisce senza.
- **Spegnerlo:** variabile `PODCAST=0`.
- **Rifare la voce:** *Run workflow* → **rigenera_podcast** (dal copione già scritto; se riesce rimanda la mail).
- **Telegram:** dopo i messaggi della newsletter il podcast va anche sul canale Telegram (`telegram_podcast.py`, uguale in POCUS e NIV): il video, che si guarda nell'app, o l'MP3 se il video supera i 49 MB che un bot può caricare. Testo in `TELEGRAM_PODCAST_TESTO`; `TELEGRAM_PODCAST = False` lo spegne. Non parte nelle prove (`dry_run`, `solo_podcast`, `solo_instagram`).
- **Voce:** femminile (Gemini «Kore», `PODCAST_GEMINI_VOCE`), per distinguerla da EM e NIV (Charon). Altre voci femminili di Gemini: Aoede, Leda, Sulafat, Erinome.
- **Mail più leggera:** col video in allegato le schede PNG non si allegano, perché scorrono già nel video (`MAIL_SCHEDE_NEL_VIDEO`); con l'MP3 o senza podcast si allegano come sempre.
- **Instagram, Facebook, YouTube:** dopo il carosello e il Reel delle schede esce il Reel con il **podcast intero** su Instagram (9:16; `IG_PODCAST_INTERO = False` torna all'estratto) e l'estratto (60-90 s, poi i saluti sui loghi) su Facebook e come Short su YouTube; il podcast completo va su YouTube e LinkedIn. L'estratto del podcast va anche su Facebook; `FB_REEL_PODCAST = False` lo esclude. `IG_REEL_PODCAST = False` spegne il Reel.
- **Solo podcast:** Actions → POCUS Weekly Digest → *Run workflow* → spunta **solo_podcast**. Selezione e sintesi come una corsa vera, poi la mail col podcast **solo a te** (secret `AVVISI_EMAIL`; se manca, la casella della newsletter), oggetto «[Prova podcast]». Niente iscritti, Telegram o social. Costa una corsa di Claude e di Gemini.
- **Prova:** il run con `dry_run` genera il podcast senza inviare nulla; lo trovi nell'artifact, cartella `podcast/`.
- **Musica:** `musica/podcast.mp3` (brano «measured_response», diverso da EM e NIV): sigle d'apertura e di chiusura e tappeto sotto la voce (`PODCAST_SIGLA_MUSICA`, `PODCAST_MUSICA_TAPPETO`). Autore e licenza in `PODCAST_MUSICA_CREDITO`.

## Controllo automatico delle sintesi

Dopo la sintesi, `controlli.py` verifica ogni scheda senza chiamate API: numeri assenti dall'abstract, accenti, falsi amici, sigle inglesi, lunghezza dei campi. È lo stesso controllo di newsletter-ps (`controlla_lint`), adattato all'ecografia (`E/e'` non è un accento sbagliato). **Segnala e basta**: l'esito va nel log («controllo sintesi») e nell'archivio della settimana (campo `lint`), l'articolo esce comunque e non parte nessuna email di avviso. Non è una validazione clinica.

## Instagram

Il mercoledì, dopo la mail, esce su Instagram **un carosello** con le schede degli articoli e la locandina del corso POCUS. Le diapositive sono
JPEG 4:5 (1080x1350): le schede e le locandine stanno intere, con bande bianche ai lati. Nel testo
ci sono l'elenco degli articoli, i corsi in programma e `www.ecm.unito.it`; la didascalia rispetta i
limiti di Instagram (2200 caratteri, 30 hashtag). La locandina esce ogni settimana, a prescindere
dalla frequenza dell'avviso su Telegram e in mail.

**Schede essenziali.** Le schede di Instagram sono diverse da quelle della mail e di Facebook: solo
numero, tipo di studio, rivista e data, titolo (in italiano) e il riquadro «Perché conta» (la rilevanza;
in mancanza, la prima frase della sintesi), con il PubMed ID. I caratteri si adattano da soli alla
lunghezza del titolo. Il codice è `instagram.py` (`dati_scheda`, `html_scheda`, `genera_schede`).

**Prima diapositiva: la pagina di iscrizione.** Il carosello e il Reel aprono con una diapositiva fatta di titolo di presentazione, schermata di `index.html` (la pagina di iscrizione, ripresa dal repo: è la stessa che pubblica GitHub Pages) in una finestra di browser con l'indirizzo vero, e l'invito «Iscriviti alla newsletter · link in bio». Nel Reel dura 4 s. Titolo, sottotitolo e invito si cambiano in `config.py` (`IG_COPERTINA_TITOLO`, `IG_COPERTINA_SOTTOTITOLO`, `IG_COPERTINA_INVITO`); `IG_COPERTINA_ISCRIZIONE = False` la toglie. Se la schermata non si genera, il carosello esce senza (nel log: «prima immagine non generata»). Il codice è `genera_copertina_iscrizione` in `instagram.py`.

**Loghi in chiusura.** L'ultima diapositiva del carosello e l'ultima dei Reel (3 s; anche in coda all'estratto del podcast, in EM) è sempre `loghi/chiusura.png`, con i tre loghi (Medicina d'Emergenza-Urgenza, Pronto Soccorso Area Critica, Emergency Ultrasound School Turin). Per cambiarla basta sostituire il file (1080x1350); `IG_LOGHI` in `config.py` ne indica il percorso.

**Invito sulle locandine dei Reel.** `REEL_INVITO_LOCANDINA` e `REEL_INVITO_SOTTO` in `config.py`; vuoto = nessuna scritta. Acceso: nei Reel (e quindi anche su Facebook e X) la locandina ha in testa «Sei un medico d'emergenza-urgenza? Partecipa ai nostri corsi!» con sotto «Date, sede e iscrizioni nella newsletter»; la locandina sta intera sotto, su fondo scuro. Il carosello non cambia. Il codice è `diapositive_reel` in `instagram.py`.

**Musica.** Il Reel delle schede ha la musica se nel repo c'è `musica/sottofondo.mp3` (`IG_MUSICA`); allora in fondo alla didascalia del Reel va il credito `IG_MUSICA_CREDITO` (licenza CC BY: l'autore va citato). Senza il file il Reel resta muto e senza credito.

**Reel delle schede.** Subito dopo il carosello esce un Reel 9:16 con le stesse diapositive, una dopo
l'altra: 3 s la copertina, da 5 a 8 s ogni scheda (secondo le parole da leggere), 4 s ogni locandina.
Le diapositive stanno in un riquadro 4:5 sotto i 240 px di sopra, che l'app copre col profilo. Senza
musica: se esiste il file `IG_MUSICA` (`musica/sottofondo.mp3` nel repo), viene messo sotto, a volume
basso e con dissolvenza finale. Va scelta una traccia senza diritti d'autore e con licenza che consenta
l'uso commerciale. `IG_REEL_SCHEDE = False` in `config.py` spegne il Reel.
Il Reel si carica con l'upload «resumable» dell'API (`rupload.facebook.com`), senza indirizzi pubblici.
Non è stato provato con l'API reale (nei test è simulata): se il primo Reel non esce, nel log cerca
«Instagram: Reel non pubblicato». Se Instagram non riesce a elaborare il video (`ProcessingFailedError`), il Reel si riprova una volta con un contenitore nuovo dopo 30 s; la pubblicazione non si ripete mai, quindi niente doppioni. Il log dice in che fase è fallito (creazione, caricamento, elaborazione, pubblicazione). Se i tre tentativi del caricamento diretto falliscono, il Reel si riprova **da un indirizzo pubblico**: il file sta pochi minuti come allegato di una release temporanea del repository (`reel-temp-…`, cancellata subito dopo, anche se Instagram rifiuta) e Instagram lo scarica da lì (serve `contents: write` nel workflow, già impostato; si spegne con la variabile `REEL_URL_GITHUB=0`). Se anche questa fallisce, ultimo tentativo dall'indirizzo del video su Facebook. Il log riporta il motivo dettagliato di Meta («stato del contenitore …», codice 2207076 = caricamento fallito lato Meta, non documentato).

**Reel anche su Facebook.** Il Reel delle schede esce anche sulla Pagina Facebook, subito dopo quello di Instagram, con `FB_PAGE_ID` e `FB_PAGE_TOKEN` (il token dei post: deve avere `pages_manage_posts`). Nella descrizione, dove Instagram dice «dal link in bio», va l'indirizzo vero della pagina di iscrizione (`FB_REEL_INVITO`: su Facebook i link si cliccano). `FB_REEL = False` in `config.py` lo spegne. Esce insieme a Instagram, quindi non con `solo_facebook` né con `solo_instagram` (la prova solo Instagram non tocca Facebook); in `dry_run` salva la descrizione in `instagram/descrizione-reel-facebook-schede.txt`. Il codice è `pubblica_reel_facebook` in `instagram.py`. Non provato con l'API reale: se il Reel non esce, nel log cerca «Facebook: Reel non pubblicato».

**Post su X.** Dopo il Reel su Instagram e su Facebook, il Reel delle schede esce anche su X (`x_social.py`): un post con il video e un testo breve (titolo e settimana, tre hashtag, niente link: X fa pagare di più i post con link). Account unico per tutte e tre le newsletter. Servono quattro secret del repo, le chiavi dell'app X con permesso di scrittura (autenticazione OAuth 1.0a, chiavi che non scadono): `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_SECRET`. Senza, X viene saltato senza errori. X addebita ogni post sui crediti dell'app (circa 0,015 $ per un post senza link, secondo il listino del 2026: da verificare su developer.x.com); a crediti finiti il post non esce e il log riporta l'errore. `X_REEL = False` in `config.py` lo spegne; `X_HASHTAG` e `X_INVITO` cambiano hashtag e riga d'invito. Non parte con `solo_instagram`; in `dry_run` il testo finisce in `instagram/testo-x.txt`. Non provato con l'API reale (nei test è simulata): se il post non esce, nel log cerca «X: post non pubblicato».

**Prova dell'invio su Instagram.** Per provare solo Instagram, senza mail, Telegram o Facebook: Actions → il workflow → *Run workflow* → spunta **solo_instagram** (e lascia spenti gli altri). Il run fa la selezione e la sintesi come una corsa vera, poi pubblica davvero su Instagram il carosello e il Reel, con la didascalia di sempre (serve anche a recuperare un'uscita mancata; se era solo una prova, i post vanno cancellati a mano dall'app). Serve che `IG_USER_ID`, `IG_PAGE_TOKEN` e `FB_PAGE_ID` siano nei secret. Il run risulta riuscito se il carosello è uscito; se il Reel non esce, nel log compare «Instagram: Reel non pubblicato». Variabile: `SOLO_INSTAGRAM`.

Serve un account Instagram **Business o Creator collegato alla Pagina Facebook**, e tre secret del repo:
`FB_PAGE_ID`, `FB_PAGE_TOKEN` (il token deve avere i permessi `instagram_basic`,
`instagram_content_publish` e `pages_read_engagement`) e `IG_USER_ID` (l'ID dell'account Instagram).
Facoltativo: `IG_PAGE_TOKEN`, un token solo per Instagram; se c'è si usa quello e `FB_PAGE_TOKEN`
(i post Facebook) non va toccato, altrimenti Instagram usa `FB_PAGE_TOKEN`.
Senza `IG_USER_ID` non succede nulla; `IG_ABILITATO=0` lo spegne. Le diapositive passano dalla Pagina
come foto **non pubblicate** (Instagram scarica da lì l'indirizzo pubblico): nulla compare su Facebook.
Un errore Instagram non blocca mai l'invio. Con `dry_run` non si chiama nessuna API: diapositive, Reel (`reel-schede.mp4`) e didascalia finiscono nell'artefatto del run (cartella `instagram/`). Il codice sta in `instagram.py`.

**Rimandare la sola mail, se è fallita.** Se nel log compare `=== Email: FALLITO ===` (per esempio `Connection unexpectedly closed` da Gmail) e le altre uscite sono andate bene, **non rilanciare tutto**: duplicheresti post, Reel e Telegram. Actions → POCUS Weekly Digest → *Run workflow* → spunta **rimanda_email**. Il workflow cerca la corsa di questa settimana (anche rossa) in cui la mail risulta fallita, e la rimanda a tutti i destinatari con articoli e podcast di quella corsa, senza chiamare Claude o Gemini e senza toccare Telegram o social. Se in quella corsa la mail è partita, **non** la rimanda (errore «nessuna corsa … con la mail fallita»), così non si duplica. Con **run_id** si sceglie una corsa precisa e allora la mail parte comunque (con un avviso se il log la dava per spedita). Prima, se l'errore è di accesso, aggiorna il secret `GMAIL_APP_PASSWORD` (le password per app si revocano cambiando la password dell'account). L'invio SMTP riprova da solo dopo 30 s e 2 min se Gmail chiude la connessione (`SMTP_PAUSE_S` in `config.py`). Equivale a *ripubblica_reel* con `ripubblica_cosa` = `email`.

**Ripubblicare solo i Reel falliti.** Actions → POCUS Weekly Digest → *Run workflow* → spunta **ripubblica_reel**. Scarica l'artifact dell'ultima corsa vera di questa settimana (o della corsa `run_id`), rimette archivio, schede di quella corsa, rifà i Reel con il codice attuale e pubblica solo le voci di **ripubblica_cosa** (predefinite: `ig_schede`; ammesse: `ig_schede`, `fb_schede`, `x`, `carosello`). Niente mail, Telegram o post di Facebook; nessuna chiamata a Claude. Con **dry_run** prepara i file senza pubblicare. Serve che la corsa originale abbia salvato `archivio/` nell'artifact (dalla prossima corsa in poi). ⚠️ Ogni voce si ripubblica ogni volta che la scegli: non riselezionare quelle già uscite, o compaiono i doppioni. Codice: `ripubblica.py` (uguale nei tre repository); in `instagram.py` le voci passano da `cfg.SOLO_REEL`.

## YouTube

Ogni mercoledì esce su YouTube uno **Short** con le schede degli articoli (lo stesso Reel di Instagram). Moduli: `youtube.py` (caricamento con la YouTube Data API v3, solo libreria standard) e `youtube_autorizza.py` (si usa una volta sola). Sono uguali nei tre repository; si spegne con `YT_ABILITATO = False` in `config.py`. Titoli e tag: `YT_TITOLI`, `YT_TAGS`, `YT_PRIVACY` (predefinita `public`). Se i secret mancano, YouTube viene saltato in silenzio. Un errore compare nel log come `[ERROR] YouTube: ...` e quindi nell'email di avviso, senza fermare il resto.

**Da fare una volta sola.**
1. Google Cloud Console (va bene il progetto di Gmail) → *API e servizi* → *Libreria* → abilita **YouTube Data API v3**.
2. *Schermata consenso OAuth* → stato **In produzione** (in «Test» il token scade dopo 7 giorni, come per Gmail).
3. *Credenziali* → *ID client OAuth* → tipo **App desktop** → scarica il JSON.
4. Sul tuo computer: `pip install google-auth-oauthlib`, poi `python youtube_autorizza.py client_secret.json`; accedi con l'account proprietario del **canale** YouTube. Lo script stampa `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`.
5. Salvali come secret in Settings → Secrets and variables → Actions.

**Limiti.**
- **Video privati.** Un progetto Google non verificato da YouTube ha i video caricati dall'API *bloccati come privati*. Il log lo segnala dopo ogni caricamento («il video è PRIVATE invece di PUBLIC»). Per sbloccarli si compila il modulo *YouTube API Services Audit* (si cerca con questo nome nella documentazione di YouTube); nel frattempo si rendono pubblici a mano da YouTube Studio.
- **Quota.** Ogni caricamento costa 1600 unità su 10.000 al giorno: circa 6 video al giorno. Il mercoledì è 1 video.
- **Shorts.** Un Short è un video verticale fino a 3 minuti: i Reel (9:16) lo sono e portano `#Shorts` in descrizione. Il podcast completo esce come video normale, con la dichiarazione «contenuto generato con IA» (voce sintetica).
- **Ripubblicare.** Le voci `yt_schede` si scelgono anche nell'opzione *ripubblica_cosa*; come per le altre, ogni voce scelta viene ripubblicata (doppioni se già uscita).

## LinkedIn (profilo personale)

Il **podcast completo** esce anche sul tuo profilo LinkedIn, con lo stesso testo dei Reel e la nota «Voce generata con intelligenza artificiale». Moduli: `linkedin.py` (Videos API e Posts API, solo libreria standard) e `linkedin_autorizza.py`, uguali nei tre repository. Si spegne con `LI_ABILITATO = False`; senza i secret LinkedIn viene saltato. Nella ripubblicazione la voce è `li_podcast`.

**Da fare una volta.**
1. Su https://www.linkedin.com/developers/apps → *Create app*. Va associata a una pagina LinkedIn di cui sei amministratore; pubblica comunque sul tuo profilo.
2. Scheda *Products*: aggiungi **Share on LinkedIn** e **Sign In with LinkedIn using OpenID Connect**. Sono self-serve, senza revisione.
3. Scheda *Auth*: in *Authorized redirect URLs* aggiungi `http://localhost:8765/callback`; copia *Client ID* e *Primary Client Secret*.
4. Sul tuo computer: `python linkedin_autorizza.py CLIENT_ID CLIENT_SECRET` (nessuna libreria da installare). Accedi a LinkedIn nel browser e consenti. Lo script stampa `LINKEDIN_TOKEN`, `LINKEDIN_AUTORE`, `LINKEDIN_SCADENZA`.
5. Salvali come secret **dell'organizzazione** (areacriticaprontosoccorso → *Settings* → *Secrets and variables* → *Actions*), così valgono per i tre repository.

**Ogni due mesi.** Il token di LinkedIn dura 60 giorni e, per le app non approvate da LinkedIn, non si rinnova da solo. Dieci giorni prima della scadenza arriva l'**avviso per email**: rifai il punto 4 e aggiorna `LINKEDIN_TOKEN` e `LINKEDIN_SCADENZA`. Se il token scade, LinkedIn viene saltato (con avviso) e il resto esce normalmente.
