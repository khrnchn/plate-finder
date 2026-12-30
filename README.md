# Plate finder

Finds available JPJ plates (fixed-price current series) for any digits, in every state. Runs on your own computer.

## Set up once

You need Python 3.10 or newer and Google Chrome.

```bash
make setup    # creates .venv and a private .env
```

Optional: put your IC number in `JPJ_ID` and your password in `JPJ_PASSWORD` in `.env`. Skip it and you type them in the login window instead.

## Run

```bash
make run
```

1. A Chrome window opens on the JPJ login page. Type the CAPTCHA and log in. If you skipped `.env`, type your ID and password too.
2. The window goes black once the app has the session. Leave it open.
3. Open http://127.0.0.1:8000, enter your numbers and press **Search**.

If JPJ logs you out mid-search, the login window opens again. Log in and the search continues with the answers it already has.

If you close the login window, press **Log in to JPJ** in the app to reopen it.

## API

```bash
curl "http://127.0.0.1:8000/plates?digits=1234,5678"
curl "http://127.0.0.1:8000/plates?digits=1234&area=johor"
```

It replies when the search ends. `complete: false` means some plates weren't checked: see `error` and `unknown`.

## Good to know

- It only searches. The client refuses to press any button except Cari, Kembali and Tutup.
- It covers "Nombor Pendaftaran Semasa" only, not "Istimewa".
- `.env` is plain text, so don't commit or share it. The app types it only into the JPJ login page.
- Run it for yourself only. It uses your JPJ session, so don't put it on a public server.
- Keep the pause between searches. JPJ's server is shared by everyone.

## Files

| File | Job |
|---|---|
| `zk_client.py` | Speaks JPJ's `/zkau` format and tracks the changing ids |
| `app.py` | Login window, search loop and API |
| `index.html` | The page |
| `tests/` | Fake JPJ site and an end-to-end check: `make test` |
