# Guida alla Migrazione da SQLite a MySQL su PythonAnywhere (Piano Free)

Questa guida descrive come passare da `db.sqlite3` (su filesystem NFS) al database **MySQL gratuito** incluso nei vecchi account PythonAnywhere Free, mantenendo un piano di rollback istantaneo.

> **Nota:** Tutte le impostazioni del progetto supportano già sia SQLite (default locale) sia MySQL (tramite variabili d'ambiente `MYSQL_*` nel file `.env`).

---

## 1. Backup completo ed export da SQLite (PRIMA di toccare qualsiasi cosa)

Apri una **Bash Console** su PythonAnywhere nella cartella del progetto e attiva il virtualenv:

```bash
cd ~/app_3dmage_management   # (o il percorso del tuo repo su PythonAnywhere)
workon <nome-tuo-virtualenv> # oppure: source venv/bin/activate
```

1. Aggiorna il codice ed esegui le nuove migrazioni su SQLite (così lo schema sorgente è allineato all'ultima versione):
   ```bash
   git pull
   python manage.py migrate
   ```
2. Crea un backup completo di sicurezza (database + `media/`):
   ```bash
   python manage.py backup_app
   ```
   Copia inoltre `db.sqlite3` per avere un punto di ripristino immediato:
   ```bash
   cp db.sqlite3 db.sqlite3.pre_mysql_bak
   ```
3. Esporta tutti i dati in JSON UTF-8 (escludendo tabelle ricreate automaticamente da Django per evitare conflitti di ID/permessi):
   ```bash
   python -Xutf8 manage.py dumpdata \
     --natural-foreign --natural-primary \
     --exclude contenttypes \
     --exclude auth.permission \
     --exclude admin.logentry \
     --exclude sessions.session \
     --indent 2 \
     -o backup_dati.json
   ```

---

## 2. Inizializzazione MySQL su PythonAnywhere

1. Nel pannello PythonAnywhere vai su **Databases -> MySQL**.
2. Inserisci una **nuova password per MySQL** (diversa dalla password dell'account PythonAnywhere) e clicca **Initialize MySQL**.
3. Una volta inizializzato, annota:
   * **MySQL host name**: `<tuo_username>.mysql.pythonanywhere-services.com`
   * **MySQL username**: `<tuo_username>`
   * **Nome database**: nella sezione *Create a database*, crea ad esempio `3dmage` → il nome completo sarà **`<tuo_username>$3dmage`** (il simbolo `$` è obbligatorio).

---

## 3. Verifica / Installazione di `mysqlclient` nel virtualenv

Sempre nella Bash Console con il virtualenv attivo:

```bash
python -c "import MySQLdb; print('OK')" || pip install mysqlclient
```

*(Su PythonAnywhere `mysqlclient` si installa generalmente da wheel precompilato oppure tramite i pacchetti di sistema già presenti).*

---

## 4. Configurazione del file `.env`

Apri (o crea) il file `.env` nella root del progetto (accanto a `manage.py`) e aggiungi le variabili MySQL:

```env
MYSQL_HOST=<tuo_username>.mysql.pythonanywhere-services.com
MYSQL_NAME=<tuo_username>$3dmage
MYSQL_USER=<tuo_username>
MYSQL_PASSWORD=<la_tua_password_mysql>
MYSQL_PORT=3306
```

> **Importante:** usando `MYSQL_*` invece di `DATABASE_URL`, eviti problemi di URL-encoding con il carattere `$` nel nome database o caratteri speciali nella password. `settings.py` imposta automaticamente `CONN_MAX_AGE=240` (sotto il `wait_timeout=300` di PythonAnywhere), `CONN_HEALTH_CHECKS=True`, `charset=utf8mb4` e `STRICT_TRANS_TABLES`.

Verifica che Django punti ora a MySQL:

```bash
python manage.py check --database default
```

---

## 5. Creazione tabelle e importazione dati su MySQL

1. Crea tutte le tabelle e gli indici su MySQL:
   ```bash
   python manage.py migrate
   ```
2. Importa i dati dal JSON esportato al passo 1:
   ```bash
   python manage.py loaddata backup_dati.json
   ```
3. Verifica veloce da shell Django che i conteggi principali corrispondano:
   ```bash
   python manage.py shell -c "
   from app_3dmage_management.models import (
       WorkOrder, PrintFile, StockItem, Project, Spool, Expense,
       Transfer, Notification, Note, Quote, RawMaterial,
   )
   for model in (
       WorkOrder, PrintFile, StockItem, Project, Spool, Expense,
       Transfer, Notification, Note, Quote, RawMaterial,
   ):
       print(f'{model.__name__}: {model.objects.count()}')
   "
   ```
4. *(Consigliato)* Rimuovi eventuali dati sensibili temporanei una volta verificato che tutto funziona:
   ```bash
   rm backup_dati.json
   ```

---

## 6. Verifica Static/Media su PythonAnywhere e Reload finale

1. Aggiorna i file statici raccolti per WhiteNoise/Nginx:
   ```bash
   python manage.py collectstatic --noinput
   python manage.py clearsessions
   ```
2. Nel pannello **Web** di PythonAnywhere, sezione **Static files**, assicurati che siano presenti le mappature servite direttamente da Nginx (così immagini e CSS/JS non occupano l'unico worker Python):
   * URL: `/static/` → Directory: `/home/<tuo_username>/<cartella_progetto>/staticfiles`
   * URL: `/media/` → Directory: `/home/<tuo_username>/<cartella_progetto>/media`
3. Clicca **Reload** sulla tua Web App nel tab **Web**.
4. Testa il comando di backup automatico in produzione (che ora userà automaticamente `mysqldump`):
   ```bash
   python manage.py backup_app
   ```

---

## 7. Rollback istantaneo (in caso di problemi)

Se qualcosa non dovesse funzionare durante il passaggio:

1. Rimuovi o commenta le righe `MYSQL_*` nel file `.env`.
2. Assicurati che `db.sqlite3` sia integro (o ripristina `cp db.sqlite3.pre_mysql_bak db.sqlite3`).
3. Clicca **Reload** nel tab **Web** di PythonAnywhere.

L'applicazione tornerà immediatamente operativa su SQLite senza perdita di dati.
