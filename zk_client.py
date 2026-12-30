"""Talks to mySIKAP's plate search over plain HTTP.

mySIKAP is built with ZK: the UI state lives on the server. Every action is a
POST to /zkau saying "event X happened on widget Y". Widget ids (uuids) are
random and get replaced whenever the server rebuilds part of the form, so this
client re-reads them from every reply. Think of a React component remounting:
the old ref is dead, so look the element up again by its stable name.
"""

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import urlencode

CATEGORY = "Nombor Pendaftaran Semasa"

# The only buttons this client may ever press. "Seterusnya" (book and pay) is
# deliberately missing, and _click refuses anything not listed here.
SAFE_BUTTONS = {"Cari", "Kembali", "Tutup"}

COMMAND = re.compile(r'(?=\["(?:addChd|addAft|addBfr|outer|rm|setAttrs?)",\[)')
COMMAND_HEAD = re.compile(r'^\["(\w+)",\["(\w+)"')
WIDGET = re.compile(r"'(zul\.\w+\.\w+)','(\w+)',\{([^}]*)\}")
WIDGET_ID = re.compile(r"\bid:'([^']*)'")
WIDGET_LABEL = re.compile(r"\blabel:'([^']*)'")
POPUP_TEXT = re.compile(r"'zul\.wgt\.Label','\w+',\{[^}]*\bvalue:'([^']+)'")
LABEL_CHANGE = re.compile(r'\["setAttr",\["\w+","label","([^"]*)"\]\]')
PRICE = re.compile(r"^[\d,]+\.\d\d$")


class SessionExpired(Exception):
    """JPJ logged us out."""


class FormLost(Exception):
    """The widget ids we hold no longer match the server's form."""


@dataclass
class Form:
    """What we currently know about the server's form."""

    desktop: str
    ids: dict[str, list[str]] = field(default_factory=dict)  # stable name -> uuids
    items: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # combobox -> (label, uuid)
    buttons: dict[str, str] = field(default_factory=dict)  # uuid -> label
    filled: set[str] = field(default_factory=set)  # comboboxes the server has put items into

    @classmethod
    def from_page(cls, seed: dict) -> "Form":
        form = cls(desktop=seed["desktop"])
        for w in seed["widgets"]:
            if w["id"]:
                form.ids.setdefault(w["id"], []).append(w["uuid"])
            if w["cls"].endswith("Combobox"):
                form.items[w["uuid"]] = [(label, uuid) for label, uuid in w["items"]]
            if w["cls"].endswith("Button"):
                form.buttons[w["uuid"]] = w["label"].strip()
        return form

    def learn(self, reply: str) -> None:
        """Update our ids from one server reply."""
        for part in COMMAND.split(reply):
            head = COMMAND_HEAD.match(part)
            if not head:
                continue
            command, target = head.groups()
            if command == "rm":
                self._forget(target)
            elif not command.startswith("setAttr"):
                self._learn_widgets(part, target if command == "addChd" else None)

    def _forget(self, uuid: str) -> None:
        self.buttons.pop(uuid, None)
        for box, items in self.items.items():
            self.items[box] = [i for i in items if i[1] != uuid]

    def _learn_widgets(self, part: str, parent: str | None) -> None:
        box = parent
        seen: set[str] = set()
        for cls, uuid, props in WIDGET.findall(part):
            name = WIDGET_ID.search(props)
            label = WIDGET_LABEL.search(props)
            text = label.group(1) if label else ""
            if name:
                if name.group(1) not in seen:
                    seen.add(name.group(1))
                    self.ids[name.group(1)] = []
                self.ids[name.group(1)].append(uuid)
            if cls.endswith("Combobox"):
                box = uuid
                self.items[uuid] = []
            elif cls.endswith("Comboitem") and box:
                if box == parent:
                    self.filled.add(box)
                self.items.setdefault(box, []).append((text, uuid))
            elif cls.endswith("Button"):
                self.buttons[uuid] = text.strip()

    def labels(self, name: str) -> list[str]:
        for uuid in self.ids.get(name, []):
            found = [label.strip() for label, _ in self.items.get(uuid, []) if label.strip()]
            if found:
                return found
        return []

    def series(self) -> list[str]:
        """The page also has a summons search whose combobox shares this id. Only the
        plate form's box is filled by the server when an area is picked."""
        for uuid in self.ids.get("chooseComboBoxId", []):
            if uuid in self.filled:
                return [label.strip() for label, _ in self.items[uuid] if label.strip()]
        return []


class PlateClient:
    """`post(body, sequence)` must send the body to /zkau and return (status, text)."""

    def __init__(self, seed: dict, post: Callable[[str, int], Awaitable[tuple[int, str]]]):
        self.form = Form.from_page(seed)
        self._post = post
        self._sequence = 400
        self.requests = 0
        self.last_popup = ""  # raw text of the latest popup, for technical details

    # ---- low level ---------------------------------------------------------

    async def _send(self, *events: tuple[str, str, dict | None]) -> str:
        body = {"dtid": self.form.desktop}
        for i, (command, uuid, data) in enumerate(events):
            body[f"cmd_{i}"] = command
            body[f"uuid_{i}"] = uuid
            if data is not None:
                body[f"data_{i}"] = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
        self._sequence = self._sequence % 999 + 1
        self.requests += 1
        status, text = await self._post(urlencode(body), self._sequence)
        if status in (401, 403, 410) or '"obsolete"' in text or '"redirect"' in text:
            raise SessionExpired("JPJ ended the session")
        if status != 200:
            raise RuntimeError(f"JPJ answered HTTP {status}")
        if '"rs"' not in text:
            raise SessionExpired("JPJ sent something that is not a form reply")
        self.form.learn(text)
        return text

    def _click(self, uuid: str) -> tuple[str, str, None]:
        label = self.form.buttons.get(uuid)
        if label not in SAFE_BUTTONS:
            raise RuntimeError(f"Refusing to press button {label!r}")
        return ("onClick", uuid, None)

    def _button(self, label: str) -> str:
        found = [u for u, text in self.form.buttons.items() if text == label]
        if not found:
            raise FormLost(f"no {label} button")
        return found[-1]

    async def _choose(self, name: str, label: str) -> str:
        for box in self.form.ids.get(name, []):
            for text, item in self.form.items.get(box, []):
                if text.strip() == label:
                    return await self._send(
                        ("onChange", box, {"value": text, "start": 0}),
                        ("onSelect", box, {"items": [item], "reference": item}),
                    )
        raise FormLost(f"{label} is not in {name}")

    async def _popup(self, reply: str) -> str | None:
        """Close a popup if the reply opened one, and say what it meant."""
        if "No. Tempahan tidak wujud" in reply:
            meaning = "taken"
        elif "Siri tidak wujud" in reply:
            meaning = "closed"
        elif "tidak tersedia untuk negeri" in reply:
            meaning = "no_series"
        else:
            meaning = None
        for cls, uuid, props in WIDGET.findall(reply):
            label = WIDGET_LABEL.search(props)
            if cls.endswith("Button") and label and label.group(1).strip() == "Tutup":
                self.last_popup = " ".join(POPUP_TEXT.findall(reply))
                await self._send(self._click(uuid))
                return meaning or "unknown"
        return meaning

    async def _back(self) -> None:
        back = self.form.ids.get("backToButtonId")
        if not back:
            raise FormLost("no back button")
        await self._send(self._click(back[0]))

    # ---- what the app uses -------------------------------------------------

    async def areas(self) -> list[str]:
        await self._choose("seriesCategoryComboBoxId", CATEGORY)
        areas = self.form.labels("plateAreaComboBoxId")
        if not areas:
            raise FormLost("the area list is empty")
        return areas

    async def prefixes(self, area: str) -> list[str]:
        """Series listed for an area. An empty list means the site offers none."""
        await self._choose("seriesCategoryComboBoxId", CATEGORY)
        meaning = await self._popup(await self._choose("plateAreaComboBoxId", area))
        if meaning == "no_series":
            return []
        prefixes = self.form.series()
        if not prefixes:
            raise FormLost(f"no series came back for {area}")
        return prefixes

    async def suffixes(self, area: str, prefix: str) -> list[str] | None:
        """Suffixes to try ('' is none), or None when the series is closed."""
        await self._choose("seriesCategoryComboBoxId", CATEGORY)
        await self._popup(await self._choose("plateAreaComboBoxId", area))
        meaning = await self._popup(await self._choose("chooseComboBoxId", prefix))
        if meaning == "closed":
            return None
        return ["", *self.form.labels("suffixComboBoxId")]

    async def search(self, area: str, prefix: str, suffix: str, number: str) -> dict:
        """One plate. status: available, taken, closed or unknown."""
        self.last_popup = ""
        await self._choose("seriesCategoryComboBoxId", CATEGORY)
        meaning = await self._popup(await self._choose("plateAreaComboBoxId", area))
        if meaning:
            return {"status": "closed" if meaning == "no_series" else meaning}
        meaning = await self._popup(await self._choose("chooseComboBoxId", prefix))
        if meaning:
            return {"status": meaning}
        if suffix:
            await self._choose("suffixComboBoxId", suffix)
        await self._choose("nomborComboBoxId", "Nombor")

        box = self.form.ids.get("noIntBoxId")
        if not box:
            raise FormLost("no number box")
        reply = await self._send(
            ("onChange", box[0], {"value": int(number), "start": len(number)}),
            self._click(self._button("Cari")),
        )
        meaning = await self._popup(reply)
        if meaning:
            return {"status": meaning}

        row = self._result_row(reply, prefix, suffix, number)
        await self._back()
        return row or {"status": "unknown"}

    @staticmethod
    def _result_row(reply: str, prefix: str, suffix: str, number: str) -> dict | None:
        """Only trust a result row that matches exactly what we asked for."""
        labels = [text.strip() for text in LABEL_CHANGE.findall(reply)]
        want = [prefix, number] + ([suffix] if suffix else [])
        for i, text in enumerate(labels):
            if PRICE.match(text) and labels[i + 1 : i + 1 + len(want)] == want:
                return {"status": "available", "price": text}
        return None
