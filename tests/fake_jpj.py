"""A tiny stand-in for mySIKAP that uses the message format captured from the real site.

It covers the awkward parts: ids that change on "Kembali", popups, series that
need a suffix, ids that go stale without warning, and sessions that end.
"""

import itertools
import json
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

CATEGORY = "Nombor Pendaftaran Semasa"
AREAS = {
    "JOHOR": {"JL": ["J"]},
    "KELANTAN": {"DFU": []},
    "MUKAH": {"QMX": []},
    "SELANGOR": {"MALAYSIA": []},
    "SIBU": {"QMX": []},
    "WILAYAH PERSEKUTUAN KUALA LUMPUR": {"VSF": [], "VSG": []},
    "WILAYAH PERSEKUTUAN PUTRAJAYA": {},
}
# The page's summons search has a combobox with the same id as the series list.
SUMMONS = [
    "Bayar Saman-Carian No.Pengenalan Lain",
    "Pembayaran Saman-Carian",
    "No.Pendaftaran Kenderaan",
    "Pembayaran Saman-No.Saman/Notis",
]
AVAILABLE = {"VSF 1234", "VSF 5678", "DFU 1234", "JL 5678 J", "QMX 5678", "MALAYSIA 1234"}
CLOSED = {"VSG"}

app = FastAPI()
state = {
    "logged_in": False,
    "booked": 0,
    "posts": 0,
    "stale_at": None,
    "expire_at": None,
    "broken": "",
    "captcha": "ABCDE",
    "captcha_seq": 0,
}
counter = itertools.count(1)
forms: dict[str, "Form"] = {}


def uid():
    return f"u{next(counter):x}Q"


class Form:
    def __init__(self):
        self.desktop = f"z_{next(counter)}"
        self.build()

    def build(self):
        self.root = uid()
        self.box = {n: uid() for n in ("category", "area", "prefix", "suffix", "mode")}
        self.number, self.find, self.back, self.book, self.close = (uid() for _ in range(5))
        self.cells = [uid() for _ in range(4)]
        self.items = {
            "category": self.make([CATEGORY, "Nombor Pendaftaran Istimewa"]),
            "area": self.make(AREAS),
            "prefix": {},
            "suffix": {},
            "mode": self.make(["Nombor", "Julat"]),
        }
        self.clear()

    def clear(self):
        self.picked = dict.fromkeys(("category", "area", "prefix", "suffix", "mode"), "")
        self.value = None

    @staticmethod
    def make(labels):
        return {uid(): label.ljust(16) if len(label) < 5 else label for label in labels}

    def fill(self, name, labels):
        old = [f'["rm",["{u}"]]' for u in self.items[name]]
        self.items[name] = self.make(labels)
        rows = ",".join(f"[\n['zul.inp.Comboitem','{u}',{{label:'{t}'}},[]]]" for u, t in self.items[name].items())
        return old + ([f'["addChd",["{self.box[name]}",{rows}]]'] if rows else [])

    def tree(self):
        names = {
            "category": "seriesCategoryComboBoxId",
            "area": "plateAreaComboBoxId",
            "prefix": "chooseComboBoxId",
            "suffix": "suffixComboBoxId",
            "mode": "nomborComboBoxId",
        }
        out = [
            {
                "cls": "zul.inp.Combobox",
                "uuid": self.box[k],
                "id": names[k],
                "label": "",
                "items": [[t, u] for u, t in self.items[k].items()],
            }
            for k in self.box
        ]
        out.append({"cls": "zul.inp.Intbox", "uuid": self.number, "id": "noIntBoxId", "label": "", "items": []})
        for u, i, label in (
            (self.find, "", "Cari"),
            (self.book, "bookingAndPayButtonId", "Seterusnya"),
            (self.back, "backToButtonId", "Kembali"),
        ):
            out.append({"cls": "zul.wgt.Button", "uuid": u, "id": i, "label": label, "items": []})
        return out

    def rebuilt(self):
        parts = []
        for w in self.tree():
            kids = ",".join(f"['zul.inp.Comboitem','{u}',{{label:'{t}'}},[]]" for t, u in w["items"])
            props = ",".join(
                p
                for p in (
                    f"id:'{w['id']}'" if w["id"] else "",
                    f"label:'{w['label']}'" if w["label"] else "",
                    "$onChange:true",
                )
                if p
            )
            parts.append(f"['{w['cls']}','{w['uuid']}',{{{props}}},[{kids}]]")
        return [f'["addChd",["{self.root}",{",".join(parts)}]]']

    def popup(self, text):
        self.close = uid()
        return [
            f"[\"addChd\",[\"{self.root}\",['zul.wnd.Window','{uid()}',{{id:'messageBox'}},["
            f"['zul.wgt.Label','{uid()}',{{value:'{text}'}},[]],"
            f"['zul.wgt.Button','{self.close}',{{$onClick:true,label:'Tutup'}},[]]]]]]"
        ]

    def event(self, command, uuid, data):
        if command == "onSelect":
            for name, box in self.box.items():
                if uuid == box and data["items"][0] in self.items[name]:
                    return self.select(name, self.items[name][data["items"][0]].strip())
        if command == "onChange" and uuid == self.number:
            self.value = data["value"]
        if command == "onClick":
            if uuid == self.book:
                state["booked"] += 1
            if uuid == self.close:
                self.clear()
            if uuid == self.back:
                self.build()
                return self.rebuilt()
            if uuid == self.find:
                return self.run()
        return []

    def select(self, name, label):
        self.picked[name] = label
        if name == "area":
            series = AREAS[label]
            if not series:
                return self.popup("Nombor semasa tidak tersedia untuk negeri yang dipilih")
            return self.fill("prefix", series) + self.fill("suffix", [])
        if name == "prefix":
            if label in CLOSED:
                return self.popup("Siri tidak wujud")
            return self.fill("suffix", AREAS[self.picked["area"]][label])
        return []

    def run(self):
        p = self.picked
        if not all((p["category"], p["area"], p["prefix"], p["mode"], self.value)):
            return self.popup("Sila lengkapkan maklumat")
        if AREAS[p["area"]][p["prefix"]] and not p["suffix"]:
            return self.popup("Siri tidak wujud")
        if p["area"] == state["broken"]:
            return self.popup("Ralat sistem")
        row = [p["prefix"], str(self.value)] + ([p["suffix"]] if p["suffix"] else [])
        if " ".join(row) not in AVAILABLE:
            return self.popup("No. Tempahan tidak wujud")
        return [f'["setAttr",["{u}","label","{t}"]]' for u, t in zip(self.cells, ["300.00", *row])]


@app.get("/public/")
async def home():
    return RedirectResponse("/public/index.zul" if state["logged_in"] else "/public/login.zul")


def login_page(modal: str = "") -> str:
    box = (
        (
            f'<div class="z-window-modal">{modal} '
            '<button type="button" onclick="this.parentNode.remove()">Tutup</button></div>'
        )
        if modal
        else ""
    )
    return f"""{box}<form method=post action=/public/dologin>
<input type=radio name=kind value=citizen data-w=citizenPRId>
<input name=username data-w=txtusername>
<input type=password name=password data-w=txtpassword>
<input name=captcha data-w=inputCaptchaId>
<img src="/public/captcha.jpg?v={state["captcha_seq"]}" width=10 height=10>
<button id=in>Log Masuk</button></form>
<script>window.zk={{Widget:{{$:e=>({{id:e.dataset.w}})}}}}</script>"""


@app.get("/public/captcha.jpg")
async def captcha_image():
    return Response(b"fake-captcha", media_type="image/jpeg")


@app.get("/public/login.zul")
async def login():
    return HTMLResponse(login_page())


@app.post("/public/dologin")
async def dologin(request: Request):
    form = {k: v[0] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    if str(form.get("captcha", "")).upper() != state["captcha"]:
        state["captcha_seq"] += 1
        return HTMLResponse(login_page("Kod sekuriti tidak SAH!"))
    if form.get("username") != "test-id" or form.get("password") != "test-pass":
        return HTMLResponse(login_page("ID Pengguna atau Kata Laluan tidak sah"))
    state["logged_in"] = True
    return RedirectResponse("/public/index.zul", 303)


@app.get("/public/index.zul")
async def index():
    if not state["logged_in"]:
        return RedirectResponse("/public/login.zul")
    return HTMLResponse("""<body><a href="#" onclick="m.hidden=0">Kenderaan</a>
<div id=m hidden><a href="#" onclick="go()">Tempahan No. Pendaftaran</a></div><script>
async function go(){const f=await (await fetch('/public/newform')).json();
 const link=a=>a.map((w,i)=>(w.nextSibling=a[i+1]||null,w))[0]||null;
 const ws=f.widgets.map(w=>({uuid:w.uuid,id:w.id,className:w.cls,getLabel:()=>w.label,
  firstChild:link(w.items.map(([t,u])=>({uuid:u,id:'',className:'zul.inp.Comboitem',getLabel:()=>t,firstChild:null})))}));
 window.zk={Desktop:{all:{[f.desktop]:{firstChild:link(ws)}}}};
 setInterval(()=>fetch('/public/idle-logout',{method:'POST'}),5000)} // like the page's own idle timer
</script>""")


@app.post("/public/idle-logout")
async def idle():
    state["logged_in"] = False


@app.get("/public/newform")
async def newform():
    form = Form()
    forms[form.desktop] = form
    summons = {
        "cls": "zul.inp.Combobox",
        "uuid": uid(),
        "id": "chooseComboBoxId",
        "label": "",
        "items": [[label, uid()] for label in SUMMONS],
    }
    return {"desktop": form.desktop, "widgets": [summons, *form.tree()]}


@app.post("/public/zkau")
async def zkau(request: Request):
    state["posts"] += 1
    if state["posts"] == state["expire_at"]:
        state["logged_in"] = False
    body = {k: v[0] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    form = forms.get(body["dtid"])
    if not state["logged_in"] or not form:
        return Response('{"rs":[["obsolete",["x","gone"]]],"rid":1}')
    if state["posts"] == state["stale_at"]:
        form.build()  # ids change and the client is not told
    out, i = [], 0
    while f"cmd_{i}" in body:
        out += form.event(body[f"cmd_{i}"], body[f"uuid_{i}"], json.loads(body.get(f"data_{i}", "null")))
        i += 1
    return Response('{"rs":[' + ",".join(out) + '],"rid":1}', media_type="text/plain")
