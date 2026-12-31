# Plate finder

Finds available JPJ plates (fixed-price current series) for any digits, in every state. Runs on your own computer.

## Set up once

You need Python 3.14 and Google Chrome. With another Python from 3.10 up, use `make setup PYTHON=python3`.

```bash
git clone https://github.com/khrnchn/plate-finder.git
cd plate-finder
make setup    # creates .venv and a private .env
```

Optional: put your IC number in `JPJ_ID` and your password in `JPJ_PASSWORD` in `.env`. The app fills the login form, reads the CAPTCHA and logs in by itself. Skip it and the login window stays for you to type in.

Or let an AI agent do it: open https://plates.khairin.my, press **Run your own** at the bottom and copy the prompt.

## Run

```bash
make run    # macOS. On Linux: .venv/bin/python app.py
```

1. A Chrome window opens on the JPJ login page. If `.env` has your ID and password, the app fills them in, reads the CAPTCHA and presses Log Masuk. A wrong CAPTCHA read is retried a few times; after that the form is left for you to finish by hand.
2. The window goes black once the app has the session. Leave it open.
3. Open http://127.0.0.1:8000, enter your numbers and press **Search**.

If JPJ logs you out mid-search, the login window opens again. Log in and the search continues with the answers it already has.

If you close the login window, press **Connect** in the app to reopen it.

## API

```bash
curl "http://127.0.0.1:8000/plates?digits=1234,5678"
curl "http://127.0.0.1:8000/plates?digits=1234&area=johor,kedah&prefix=J"
```

It replies when the search ends. `complete: false` means some plates weren't checked: see `error` and `unknown`.

## What the answers mean

| Answer | Meaning |
|---|---|
| Available | JPJ showed this exact plate with a price |
| Confirmed unavailable | JPJ said the number isn't on offer, or the series isn't open |
| Not checked yet | The search hasn't reached that area |
| Could not be verified | JPJ gave no clear answer. **Retry failed checks** redoes only those areas |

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
| `captcha.py` | Reads the login CAPTCHA image |
| `app.py` | Login window, search loop and API |
| `index.html` | The page |
| `tests/` | Fake JPJ site, an end-to-end check, and a check of every page state: `make test` |
