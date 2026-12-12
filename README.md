# InVibe — Mini Gestionale Pratiche

## Panoramica e Link Demo Live

Mini gestionale per pratiche di viaggio di gruppo: importa la pratica (JSON), genera il piano rate di ogni partecipante, importa i bonifici ricevuti (CSV) e mostra quanto è stato incassato e quanto manca. Backend FastAPI, frontend statico, database SQLite in locale o PostgreSQL.

- **Demo live:** https://invibe-case.onrender.com
- **Swagger / API:** https://invibe-case.onrender.com/docs

## Avvio rapido in locale e test

Serve Python 3.12. I comandi sono per Windows PowerShell; su macOS/Linux usare `.venv/bin/python` al posto di `.\.venv\Scripts\python`.

**SQLite (zero configurazione, crea `invibe.db` al primo avvio):**

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn app.main:app --reload
```

**PostgreSQL:** impostare `DATABASE_URL` nella stessa finestra prima dell'avvio (il file `.env` non viene letto in automatico). Le tabelle mancanti vengono create all'avvio; lo schema di riferimento è `db/schema.sql`.

```powershell
$env:DATABASE_URL = "postgresql://utente:password@localhost:5432/invibe"
.\.venv\Scripts\python -m uvicorn app.main:app --reload
```

L'interfaccia è su http://127.0.0.1:8000, Swagger su http://127.0.0.1:8000/docs. Per provarla: caricare la pratica demo, poi i bonifici demo (file in `sample_data/`).

**Test (64 test, sempre su SQLite temporaneo, mai su `DATABASE_URL`):**

```powershell
.\.venv\Scripts\python -m pytest -v
```

**Deploy:** `render.yaml` definisce il web service; `DATABASE_URL` (Session Pooler URI di Supabase) si inserisce nella dashboard di Render.

## Funzionalità completate, semplificazioni e limiti noti

### Funzionalità completate (Parte A2–A4)

- Import pratica da JSON con validazione; reimportare lo stesso `practice_id` non modifica nulla.
- Piano rate per partecipante: importi in `Decimal`, arrotondati al centesimo, con l'ultima rata a saldo del resto.
- Import bonifici da CSV **idempotente** su `id_movimento`; le righe non riconosciute sono restituite con numero di riga e motivo.
- Riconoscimento del bonifico tramite IBAN virtuale (pratica) e causale (codice pratica, nome, cognome come parole intere), ignorando maiuscole e **accenti**.
- **Imputazione a cascata** sulle rate aperte in ordine di scadenza; l'eccedenza resta visibile come credito non imputato.
- Riepiloghi per pratica, partecipante e rata (`SALDATA`, `PARZIALE`, `DA PAGARE`) con il dettaglio dei movimenti.
- API REST: `GET /health`, `GET /api/status`, `GET /api/practices`, `GET /api/practices/{practice_id}`, `POST /api/practices/import`, `POST /api/payments/import`, `POST /api/demo/load-practice`, `POST /api/demo/load-payments`, `POST /api/demo/reset`.

### Semplificazioni e limiti noti

- Nessun login né permessi (come da traccia): nella sandbox demo import e reset sono aperti a chiunque. Non inserire dati reali.
- Nessun pagamento cumulativo per conto di altri: ogni bonifico va a un solo partecipante.
- Il matching si basa sulla causale (codice pratica + nome e cognome): causali incomplete o ambigue vengono scartate.
- Le righe scartate compaiono solo nella risposta dell'import: non sono salvate in una coda da lavorare.
- Nessuna segnalazione delle rate scadute.
- Nessuna integrazione bancaria o di fatturazione reale.
- SQLite salva i `NUMERIC` in floating point (i calcoli sono comunque in `Decimal` lato Python); PostgreSQL usa `NUMERIC` esatto.
- Schema creato all'avvio, senza migrazioni automatiche.

## Parte A1 — Struttura dei dati ed entità principali

| Entità | Tabella | Contenuto |
|---|---|---|
| Pratica | `practices` | Codice pratica, **IBAN virtuale unico**, destinazione, date del turno |
| Partecipante | `participants` | Nome, cognome, codice unico all'interno della pratica |
| Servizio | `services` | Voce acquistabile della pratica (codice e nome) |
| Rata | `installments` | Numero, percentuale, **importo** e **scadenza**, per singolo partecipante |
| Pagamento | `payments` | Bonifico: `movement_id` unico, data, importo, causale |
| Utente | `users` | Predisposta per la futura area riservata |

Due tabelle ponte:

- `participant_services` collega partecipante e servizio e **congela il prezzo** al momento della prenotazione: una variazione successiva del listino non altera lo storico.
- `payment_allocations` registra **quanto di ogni bonifico copre ciascuna rata**: un bonifico può coprire più rate e una rata può ricevere più bonifici.

```text
 services N -------------- 1 practices 1 --------------- N payments
    | 1                          | 1                        | N   | 1
    |                            |          +---------------+     |
    | N                          | N        | 1                   | N
 participant_services N ---- 1 participants-+            payment_allocations
                                 | N    | 1                       | N
                                 |      |                         | 1
      users (0..1) --------------+      +----- N installments ----+
```

Lettura: `1` e `N` indicano la cardinalità. `practices.virtual_iban` è **UNIQUE**: c'è un solo IBAN virtuale per pratica, condiviso da tutti i partecipanti, che vengono quindi distinti tramite la causale.

Semplificazioni della demo: la tabella `users` esiste ma non c'è autenticazione; non ci sono saldi a credito spendibili né rimborsi automatici.

## Parte B — Analisi dei rischi

| Rischio | Conseguenza concreta per InVibe | Probabilità e impatto | Contromisura proposta |
|---|---|---|---|
| Causali errate o incomplete, o bonifici cumulativi, sull'IBAN virtuale unico di pratica | Incassi non attribuiti o attribuiti alla persona sbagliata: solleciti a chi ha già pagato e ore di riconciliazione manuale | Probabilità: Alta · Impatto: Alto | Coda di riconciliazione assistita e codice causale univoco, breve, per partecipante, copiabile con un click |
| Accesso non autorizzato ai dati personali e contabili dei partecipanti | Violazione GDPR con obblighi di notifica, possibili sanzioni e perdita di fiducia di clienti e partner | Probabilità: Media · Impatto: Alto | Autenticazione robusta (MFA per lo staff), RBAC, controlli server-side anti-IDOR, cifratura in transito e a riposo, segreti fuori dal codice, audit log degli accessi |
| Modifiche alla pratica a pagamenti già avviati (cambio servizi, ritiro di un partecipante) | Residui errati, rimborsi o penali calcolati male, contestazioni non ricostruibili | Probabilità: Alta · Impatto: Alto | Pagamenti e allocazioni storiche immutabili; variazioni gestite con eventi contabili tracciati (note di credito, penali, ricalcolo delle sole rate future aperte o rimborso esplicito) |
| Import duplicati o elaborazioni concorrenti dei flussi bancari | Stesso incasso contato due volte: rate saldate solo sulla carta e ammanco di cassa | Probabilità: Media · Impatto: Alto | Vincoli di unicità su `id_movimento`, API idempotenti, allocazione in transazione atomica con lock sulla riga del partecipante o della pratica |
| Disallineamento tra incassi nel gestionale, audit trail e fatturazione esterna | Fatture mancanti, doppie o di importo errato e problemi in sede contabile e fiscale | Probabilità: Media · Impatto: Medio | Audit log append-only su ogni operazione finanziaria, fatturazione con pattern outbox e chiavi di idempotenza, riconciliazioni periodiche automatiche |

## Come ho utilizzato l'AI

- Ho usato Claude Code per lo scaffolding, l'implementazione iterativa in sprint e la scrittura dei test.
- Mi sono confrontato con l'AI in fase di definizione del modello dati e dei rischi.
- Ho deciso io l'architettura: monolite FastAPI con supporto SQLite e PostgreSQL e tabelle ponte `participant_services` e `payment_allocations`.
- Ho guidato le regole contabili: aritmetica rigorosa in `Decimal`, idempotenza e gestione dei casi limite.
- Ho rivisto il codice ed eseguito 64 test pytest sui dati demo e sui casi limite (arrotondamenti dispari, cascata multi-rata, duplicati, causali ambigue).
- Ho verificato l'app su PostgreSQL 17 e provato l'interfaccia a mano; dai test è emersa la normalizzazione degli accenti, che ho aggiunto.
- Limiti residui: quelli elencati sopra, in particolare assenza di autenticazione e di una coda di riconciliazione.
- Tempo impiegato: 2 ore.
