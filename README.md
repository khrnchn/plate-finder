# Plate finder

Finds available JPJ plates (fixed-price current series) for any digits, in every state. Try it at https://plates.khairin.my, or run it on your own computer.

Unofficial personal project, not affiliated with JPJ.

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
| Not reached | The search hasn't checked that area yet |
| Requires retry | JPJ gave no clear answer. **Retry** redoes only those areas |

## Good to know

- It only searches. The client refuses to press any button except Cari, Kembali and Tutup.
- It covers "Nombor Pendaftaran Semasa" only, not "Istimewa".
- `.env` is plain text, so don't commit or share it. The app types it only into the JPJ login page.
- Everyone who can open the app searches through your JPJ session, so keep your copy on your own computer.
- Keep the pause between searches. JPJ's server is shared by everyone.

## Settings

Optional environment variables:

| Name | Default | Meaning |
|---|---|---|
| `BIND_HOST` | `127.0.0.1` | Address to listen on. The Dockerfile sets `0.0.0.0` |
| `PORT` | `8000` | Port to listen on |
| `PAUSE` | `0.5` | Seconds between searches |
| `HEADLESS` | off | `1` runs without a login window, using `JPJ_ID` and `JPJ_PASSWORD` from `.env` or the environment |
| `ALLOWED_HOSTS` | `127.0.0.1,localhost` | Host names the app answers to |
| `SEARCH_LIMIT_PER_IP`, `SEARCH_LIMIT_PER_IP_WINDOW` | `10`, `600` | Searches one visitor may start, per number of seconds |
| `SEARCH_LIMIT_GLOBAL`, `SEARCH_LIMIT_GLOBAL_WINDOW` | `60`, `3600` | The same for everyone together |

## Host it

The `Dockerfile` runs the app without a login window. On [Railway](https://railway.com), create a service from the repo and set:

| Variable | Value |
|---|---|
| `JPJ_ID`, `JPJ_PASSWORD` | Your mySIKAP login |
| `ALLOWED_HOSTS` | The host names you serve it on, separated by commas |
| `PORT` | `8000` |

Anyone with the link searches through your JPJ session. Run one copy only, since the login and the queue live in memory.

## Code

```text
app.py               Web server and API
plate_finder/
  finder.py          Login, queue and search loop
  zk_client.py       Speaks JPJ's /zkau format and tracks the changing ids
  jpj_page.py        JavaScript that runs inside the JPJ page
  captcha.py         Reads the login CAPTCHA image
static/              The page: HTML, CSS, JavaScript and share image
tests/
  fake_jpj.py        A fake JPJ site
  test_app.py        End-to-end check against the fake site
  test_ui.py         Every state of the page
```

`make test` runs both checks. They never contact JPJ.
