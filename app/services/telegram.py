"""Bot do Telegram: avisos com foto, comandos (/status, /pausar...) e pareamento por código.

O usuário cria o bot no @BotFather e cola o token no painel. Para autorizar um chat, ele abre o
link ``t.me/<bot>?start=<código>`` mostrado no painel (ou manda o código ao bot). Só os chats
pareados recebem avisos e podem dar comandos.

Com várias impressoras, os comandos aceitam o número ou parte do nome (``/pausar ender``,
``/pausar 2``); sem isso, o bot age direto quando só uma impressora faz sentido e, senão, pergunta
qual com botões. Os botões levam o id da impressora (``pause:<id>``).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

import httpx

from app.config import ConfigStore, new_pairing_code
from app.i18n import fmt_duration, t
from app.printer import base as ff
from app.services.monitor import format_adjust

log = logging.getLogger("vigia.telegram")

API_BASE = "https://api.telegram.org"
POLL_TIMEOUT = 25
MAX_ATTEMPTS_PER_CHAT = 5
LOCK_SECONDS = 3600
ROTATE_AFTER_FAILURES = 20
TELEGRAM_VIDEO_LIMIT = 49 * 1024 * 1024   # bots só enviam arquivos de até 50 MB

COMMANDS = {
    "/start": "help", "/ajuda": "help", "/help": "help",
    "/status": "status",
    "/foto": "photo", "/photo": "photo",
    "/pausar": "pause", "/pause": "pause",
    "/retomar": "resume", "/resume": "resume",
    "/cancelar": "cancel", "/cancel": "cancel",
    "/luz": "light", "/light": "light",
    "/ajustar": "adjust", "/adjust": "adjust",
}

ADJUST_WORDS = {
    "bico": "nozzle", "nozzle": "nozzle", "hotend": "nozzle", "extrusora": "nozzle",
    "mesa": "bed", "bed": "bed",
    "velocidade": "speed", "speed": "speed", "vel": "speed",
    "fluxo": "flow", "flow": "flow",
    "ventoinha": "fan", "ventilador": "fan", "fan": "fan",
    "z": "z",
}


LIGHT_WORDS = {"on": True, "ligar": True, "liga": True, "1": True,
               "off": False, "desligar": False, "desliga": False, "0": False}


class TelegramError(Exception):
    pass


class TelegramBot:
    def __init__(self, store: ConfigStore, fleet,
                 http: httpx.AsyncClient | None = None, api_base: str = API_BASE, library=None):
        self.store = store
        self.fleet = fleet
        self.library = library
        self.http = http or httpx.AsyncClient(timeout=POLL_TIMEOUT + 10)
        self.api_base = api_base.rstrip("/")
        self.last_error = ""
        self._attempts: dict[int, list[float]] = {}
        self._failures = 0

    @property
    def lang(self) -> str:
        return self.store.config.language

    # ---- API -------------------------------------------------------------------------------
    async def call(self, method: str, token: str | None = None, files: dict | None = None, **params):
        token = token or self.store.config.telegram.token
        if not token:
            raise TelegramError("token não configurado")
        url = f"{self.api_base}/bot{token}/{method}"
        try:
            if files:
                data = {k: (json.dumps(v) if isinstance(v, (dict, list)) else str(v)) for k, v in params.items()}
                r = await self.http.post(url, data=data, files=files)
            else:
                r = await self.http.post(url, json=params)
        except httpx.HTTPError as e:
            raise TelegramError(f"sem conexão com o Telegram ({type(e).__name__})") from e
        try:
            body = r.json()
        except ValueError as e:
            raise TelegramError(f"resposta inválida do Telegram (HTTP {r.status_code})") from e
        if not body.get("ok"):
            raise TelegramError(body.get("description") or f"HTTP {r.status_code}")
        return body["result"]

    async def validate_token(self, token: str) -> str:
        me = await self.call("getMe", token=token.strip())
        return me.get("username", "")

    async def send(self, chat_id: int, text: str, buttons: list[list[tuple[str, str]]] | None = None,
                   photo: bytes | None = None) -> None:
        markup = None
        if buttons:
            markup = {"inline_keyboard": [[{"text": label, "callback_data": data} for label, data in row]
                                          for row in buttons]}
        if photo:
            params = {"chat_id": chat_id, "caption": text[:1024]}
            if markup:
                params["reply_markup"] = markup
            await self.call("sendPhoto", files={"photo": ("vigia.jpg", photo, "image/jpeg")}, **params)
        else:
            params = {"chat_id": chat_id, "text": text}
            if markup:
                params["reply_markup"] = markup
            await self.call("sendMessage", **params)

    # ---- laço de mensagens -----------------------------------------------------------------
    async def run(self) -> None:
        offset: int | None = None
        current_token = None
        while True:
            tg = self.store.config.telegram
            if not (tg.enabled and tg.token):
                await asyncio.sleep(3)
                continue
            if tg.token != current_token:
                current_token, offset = tg.token, None
            try:
                params = {"timeout": POLL_TIMEOUT, "allowed_updates": ["message", "callback_query"]}
                if offset is not None:
                    params["offset"] = offset
                updates = await self.call("getUpdates", **params)
                self.last_error = ""
            except TelegramError as e:
                self.last_error = str(e)
                log.warning("Telegram: %s", e)
                await asyncio.sleep(10)
                continue
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    await self.handle(update)
                except Exception:
                    log.exception("erro ao tratar mensagem do Telegram")

    async def handle(self, update: dict) -> None:
        if cq := update.get("callback_query"):
            await self._handle_callback(cq)
            return
        msg = update.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        text = (msg.get("text") or "").strip()
        if chat_id is None or not text:
            return
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@", 1)[0].lower()
        arg = arg.strip()

        if chat_id not in self.store.config.telegram.chat_ids:
            await self._pair(chat_id, arg if cmd == "/start" else text)
            return

        action = COMMANDS.get(cmd)
        if action == "help":
            await self.send(chat_id, t(self.lang, "tg.help"))
        elif action == "status":
            await self._for_each(chat_id, arg, self.send_status)
        elif action == "photo":
            await self._for_each(chat_id, arg, self.send_photo, only_with_camera=True)
        elif action in ("pause", "resume", "cancel", "light"):
            await self._pick(chat_id, action, arg)
        elif action == "adjust":
            await self._adjust_command(chat_id, arg)
        else:
            await self.send(chat_id, t(self.lang, "tg.unknown"))

    # ---- várias impressoras ----------------------------------------------------------------
    def monitors(self) -> list:
        return self.fleet.ordered()

    def find(self, query: str):
        """Impressora pelo número (1, 2...) ou por parte do nome (``ender``)."""
        mons = self.monitors()
        q = query.strip().casefold()
        if not q:
            return None
        if q.isdigit() and 1 <= int(q) <= len(mons):
            return mons[int(q) - 1]
        return next((m for m in mons if q in m.name.casefold()), None)

    async def _for_each(self, chat_id: int, arg: str, fn, only_with_camera: bool = False) -> None:
        mons = self.monitors()
        if not mons:
            await self.send(chat_id, t(self.lang, "tg.no_printers"))
            return
        if arg:
            mon = self.find(arg)
            if mon is None:
                await self.send(chat_id, t(self.lang, "tg.which_not_found", query=arg))
                return
            mons = [mon]
        if only_with_camera:
            with_cam = [m for m in mons if m.working_cameras()]
            if not with_cam:
                await self.send(chat_id, t(self.lang, "tg.no_photo"))
                return
            mons = with_cam
        for mon in mons:
            await fn(chat_id, mon)

    @staticmethod
    def _fits(action: str, mon) -> bool:
        st = mon.status
        if action == "pause":
            return bool(st and st.state == ff.PRINTING)
        if action == "resume":
            return bool(st and st.state == ff.PAUSED)
        if action == "cancel":
            return bool(st and st.active)
        if action == "light":
            return bool(mon.capabilities.get("light") and mon.online)
        return False

    async def _pick(self, chat_id: int, action: str, arg: str) -> None:
        """Age direto quando só uma impressora faz sentido; com mais de uma, pergunta qual."""
        mons = self.monitors()
        if not mons:
            await self.send(chat_id, t(self.lang, "tg.no_printers"))
            return
        light_arg = ""
        if action == "light" and arg.split() and arg.split()[-1].lower() in LIGHT_WORDS:
            *rest, light_arg = arg.split()
            arg = " ".join(rest)
        if arg:
            mon = self.find(arg)
            if mon is None:
                await self.send(chat_id, t(self.lang, "tg.which_not_found", query=arg))
                return
            candidates = [mon]
        elif len(mons) == 1:
            candidates = mons
        else:
            candidates = [m for m in mons if self._fits(action, m)]
        if not candidates:
            await self.send(chat_id, t(self.lang, "tg.none_" + action))
        elif len(candidates) > 1:
            buttons = [[(m.name, f"{action}?:{m.id}" if action == "cancel" else f"{action}:{m.id}")]
                       for m in candidates]
            await self.send(chat_id, t(self.lang, "tg.which"), buttons=buttons)
        else:
            await self._act(chat_id, action, candidates[0], light_arg)

    async def _act(self, chat_id: int, action: str, mon, light_arg: str = "") -> None:
        if action == "cancel":
            await self._ask_cancel(chat_id, mon)
        elif action == "light":
            st = mon.status
            on = LIGHT_WORDS[light_arg] if light_arg else not (st and st.led)
            await self._command(chat_id, mon, "light_on" if on else "light_off")
        else:
            await self._command(chat_id, mon, action)

    async def _pair(self, chat_id: int, code: str) -> None:
        now = time.time()
        attempts = [a for a in self._attempts.get(chat_id, []) if now - a < LOCK_SECONDS]
        if len(attempts) >= MAX_ATTEMPTS_PER_CHAT:
            await self.send(chat_id, t(self.lang, "tg.locked"))
            return
        tg = self.store.config.telegram
        if code and tg.pairing_code and code == tg.pairing_code:
            self._attempts.pop(chat_id, None)
            self.store.update(telegram={"chat_ids": [*tg.chat_ids, chat_id], "pairing_code": new_pairing_code()})
            await self.send(chat_id, t(self.lang, "tg.paired") + "\n\n" + t(self.lang, "tg.help"))
            return
        if code:  # mensagem vazia ou /start sem código não conta como tentativa
            attempts.append(now)
            self._attempts[chat_id] = attempts
            self._failures += 1
            if self._failures >= ROTATE_AFTER_FAILURES:
                self._failures = 0
                self.store.update(telegram={"pairing_code": new_pairing_code()})
        await self.send(chat_id, t(self.lang, "tg.not_paired"))

    async def _handle_callback(self, cq: dict) -> None:
        chat_id = ((cq.get("message") or {}).get("chat") or {}).get("id")
        data = cq.get("data", "")
        await self.call("answerCallbackQuery", callback_query_id=cq.get("id"))
        if chat_id not in self.store.config.telegram.chat_ids:
            return
        if data == "cancel-no":
            await self.send(chat_id, t(self.lang, "tg.kept"))
            return
        if data.startswith("adj:"):
            _, printer_id, kind, raw = (data.split(":", 3) + ["", "", ""])[:4]
            mon = self.fleet.get(printer_id)
            if mon is None:
                await self.send(chat_id, t(self.lang, "tg.which_not_found", query=printer_id or "?"))
            else:
                await self._adjust(chat_id, mon, kind, raw)
            return
        action, _, printer_id = data.partition(":")
        mons = self.monitors()
        mon = self.fleet.get(printer_id) if printer_id else (mons[0] if len(mons) == 1 else None)
        if mon is None:
            await self.send(chat_id, t(self.lang, "tg.which_not_found", query=printer_id or "?"))
            return
        if action in ("pause", "resume", "light"):
            await self._act(chat_id, action, mon)
        elif action == "cancel?":
            await self._ask_cancel(chat_id, mon)
        elif action == "cancel!":
            await self._command(chat_id, mon, "cancel")
        elif action == "photo":
            await self.send_photo(chat_id, mon)

    # ---- ajustes durante a impressão --------------------------------------------------------
    async def _adjust_command(self, chat_id: int, arg: str) -> None:
        """``/ajustar [impressora] <bico|mesa|velocidade|fluxo|ventoinha|z> <valor>``."""
        words = arg.split()
        idx = next((i for i, w in enumerate(words) if w.casefold() in ADJUST_WORDS), None)
        if idx is None or idx + 1 >= len(words) or not _is_number(words[idx + 1]):
            await self.send(chat_id, t(self.lang, "tg.adjust_usage"))
            return
        kind, raw, query = ADJUST_WORDS[words[idx].casefold()], words[idx + 1], " ".join(words[:idx])
        mons = self.monitors()
        if not mons:
            await self.send(chat_id, t(self.lang, "tg.no_printers"))
            return
        if query:
            mon = self.find(query)
            if mon is None:
                await self.send(chat_id, t(self.lang, "tg.which_not_found", query=query))
                return
            candidates = [mon]
        else:
            candidates = [m for m in mons if kind in m.adjustments and m.status and m.status.active]
            if not candidates and len(mons) == 1:
                candidates = mons   # deixa o monitor explicar por que não dá
        if not candidates:
            await self.send(chat_id, t(self.lang, "tg.none_adjust"))
        elif len(candidates) > 1:
            buttons = [[(m.name, f"adj:{m.id}:{kind}:{raw}")] for m in candidates]
            await self.send(chat_id, t(self.lang, "tg.which"), buttons=buttons)
        else:
            await self._adjust(chat_id, candidates[0], kind, raw)

    async def _adjust(self, chat_id: int, mon, kind: str, raw: str) -> None:
        """Valor com sinal (``+5``, ``-0.02``) é relativo ao atual; sem sinal, é o valor final."""
        try:
            value = float(raw.replace(",", "."))
            if raw[:1] in "+-":
                current = _current_adjust(mon.status, kind)
                if current is None:
                    raise ff.Refused(t(self.lang, "tg.adjust_unknown_current"))
                value += current
            applied = await mon.adjust(kind, value, by="telegram")
        except (ff.PrinterError, ValueError) as e:
            await self.send(chat_id, t(self.lang, "tg.failed", printer=mon.name, error=str(e)))
            return
        await self.send(chat_id, t(self.lang, "tg.adjusted", printer=mon.name,
                                   setting=t(self.lang, "adj." + kind), shown=format_adjust(kind, applied)))

    async def _ask_cancel(self, chat_id: int, mon) -> None:
        st = mon.status
        file = st.file if st else ""
        await self.send(chat_id, t(self.lang, "tg.cancel_confirm", printer=mon.name, file=file or "?"),
                        buttons=[[(t(self.lang, "btn.cancel_yes"), f"cancel!:{mon.id}"),
                                  (t(self.lang, "btn.cancel_no"), "cancel-no")]])

    async def _command(self, chat_id: int, mon, action: str) -> None:
        try:
            await mon.command(action, by="telegram")
        except (ff.PrinterError, ValueError) as e:
            await self.send(chat_id, t(self.lang, "tg.failed", printer=mon.name, error=str(e)))
            return
        await self.send(chat_id, t(self.lang, "tg.done", printer=mon.name))

    # ---- textos ----------------------------------------------------------------------------
    def status_text(self, mon) -> str:
        lang = self.lang
        head = f"🖨️ {mon.name}"
        cfg = mon.cfg
        if cfg is None or not cfg.configured:
            return f"{head} — {t(lang, 'state.unconfigured')}"
        if not mon.online or mon.status is None:
            return f"{head} — {t(lang, 'state.offline')}" + (f"\n{mon.last_error}" if mon.last_error else "")
        st = mon.status
        lines = [f"{head} — {t(lang, 'state.' + st.state)}"]
        if st.file:
            lines.append(t(lang, "status.file", file=st.file))
        if st.active and st.progress is not None:
            if st.layer_total:
                lines.append(t(lang, "status.progress", progress=st.progress, layer=st.layer or 0,
                               layers=st.layer_total))
            else:
                lines.append(t(lang, "status.progress_only", progress=st.progress))
            if line := eta_text(lang, mon.eta_snapshot()):
                lines.append(line)
        if st.nozzle is not None:
            lines.append(t(lang, "status.temps", nozzle=_n(st.nozzle), nozzle_target=_n(st.nozzle_target),
                           bed=_n(st.bed), bed_target=_n(st.bed_target)))
        if st.active:
            extra = [f"{t(lang, 'adj.' + k)} {format_adjust(k, v)}"
                     for k in ("speed", "flow", "fan", "z")
                     if k in mon.adjustments and (v := _current_adjust(st, k)) is not None]
            if extra:
                lines.append(" · ".join(extra))
        return "\n".join(lines)

    def _buttons(self, mon) -> list | None:
        st = mon.status
        if st and st.state == ff.PRINTING:
            return [[(t(self.lang, "btn.pause"), f"pause:{mon.id}"), (t(self.lang, "btn.cancel"), f"cancel?:{mon.id}")]]
        if st and st.state == ff.PAUSED:
            return [[(t(self.lang, "btn.resume"), f"resume:{mon.id}"), (t(self.lang, "btn.cancel"), f"cancel?:{mon.id}")]]
        return None

    async def send_status(self, chat_id: int, mon) -> None:
        photo = mon.photo() if self.store.config.telegram.send_photo else None
        await self.send(chat_id, self.status_text(mon), buttons=self._buttons(mon), photo=photo)

    async def send_photo(self, chat_id: int, mon) -> None:
        """/foto: uma foto de cada câmera da impressora (álbum, se tiver mais de uma)."""
        shots = [(mon.camera_name(cam), data) for cam in mon.working_cameras() if (data := cam.jpeg())]
        if len(shots) > 1:
            text = self.status_text(mon)
            media = [{"type": "photo", "media": f"attach://foto{i}",
                      "caption": (f"{name}\n\n{text}" if i == 0 else name)[:1024]}
                     for i, (name, _) in enumerate(shots)]
            files = {f"foto{i}": (f"vigia{i}.jpg", data, "image/jpeg") for i, (_, data) in enumerate(shots)}
            await self.call("sendMediaGroup", files=files, chat_id=chat_id, media=media)
        elif shots:
            await self.send(chat_id, self.status_text(mon), photo=shots[0][1])
        else:
            await self.send(chat_id, t(self.lang, "tg.no_photo_of", printer=mon.name))

    def event_text(self, event: dict, mon=None) -> str:
        lang = self.lang
        data = dict(event.get("data") or {})
        if "by" in data:
            data["by"] = t(lang, "by." + data["by"])
        if "setting" in data:
            data["setting"] = t(lang, "adj." + data["setting"])
        if "calibration" in data:
            data["calibration"] = t(lang, "cal." + data["calibration"])
        data.setdefault("file", "")
        data.setdefault("printer", mon.name if mon else "—")
        text = t(lang, "event." + event["kind"], **data)
        if event["kind"] == "finished" and data.get("duration"):
            text += "\n" + t(lang, "event.duration", duration=fmt_duration(data["duration"]))
        if mon is not None and event["kind"] in ("started", "paused", "resumed"):
            text += "\n\n" + self.status_text(mon)
        if event["kind"] == "timelapse_ready" and data.get("mode") == "interval":
            text += "\n" + t(lang, "tg.timelapse_by_time")
        return text

    # ---- avisos ----------------------------------------------------------------------------
    async def on_event(self, event: dict, mon=None) -> None:
        tg = self.store.config.telegram
        if not (tg.enabled and tg.token and tg.chat_ids):
            return
        kind = event["kind"]
        wanted = {
            "started": tg.notify_start,
            "paused": tg.notify_pause, "resumed": tg.notify_pause, "error": tg.notify_pause,
            "finished": tg.notify_finish, "cancelled": tg.notify_finish,
            "offline": tg.notify_offline, "online": tg.notify_offline,
            "adjusted": False,   # fica só na lista de eventos; quem ajustou pelo Telegram já recebe a resposta
            "calibration_started": False,
            "calibrated": tg.notify_finish, "calibration_failed": tg.notify_finish,
            "timelapse_ready": tg.notify_finish and self._timelapse_wanted(mon),
            "timelapse_failed": tg.notify_finish and self._timelapse_wanted(mon),
        }.get(kind, True)
        if not wanted:
            return
        if kind == "timelapse_ready":
            await self._send_timelapse(event, mon)
            return
        buttons = None
        if mon is not None:
            if kind == "paused":
                buttons = [[(t(self.lang, "btn.resume"), f"resume:{mon.id}"),
                            (t(self.lang, "btn.cancel"), f"cancel?:{mon.id}")]]
            elif kind in ("started", "resumed"):
                buttons = [[(t(self.lang, "btn.pause"), f"pause:{mon.id}"),
                            (t(self.lang, "btn.photo"), f"photo:{mon.id}")]]
        photo = None
        if mon is not None and tg.send_photo and kind not in ("offline", "online", "timelapse_failed"):
            photo = mon.photo()
        text = self.event_text(event, mon)
        for chat_id in tg.chat_ids:
            try:
                await self.send(chat_id, text, buttons=buttons, photo=photo)
            except TelegramError as e:
                self.last_error = str(e)
                log.warning("não consegui avisar o chat %s: %s", chat_id, e)

    @staticmethod
    def _timelapse_wanted(mon) -> bool:
        cfg = mon.cfg if mon is not None else None
        return bool(cfg is None or cfg.timelapse.telegram)

    async def _send_timelapse(self, event: dict, mon=None) -> None:
        text = self.event_text(event, mon)
        found = self.library.get((event.get("data") or {}).get("video", "")) if self.library else None
        video = found[1] if found else None
        too_big = video is not None and video.exists() and video.stat().st_size > TELEGRAM_VIDEO_LIMIT
        for chat_id in list(self.store.config.telegram.chat_ids):
            try:
                if video is not None and video.exists() and not too_big:
                    info = found[0]
                    params = {"chat_id": chat_id, "caption": text[:1024], "supports_streaming": True,
                              "width": info.get("width") or 0, "height": info.get("height") or 0,
                              "duration": round(info.get("seconds") or 0)}
                    mime = "video/mp4" if video.suffix == ".mp4" else "video/webm"
                    data = await asyncio.to_thread(video.read_bytes)
                    await self.call("sendVideo", files={"video": (video.name, data, mime)}, **params)
                else:
                    extra = "\n" + t(self.lang, "tg.timelapse_too_big") if too_big else ""
                    await self.send(chat_id, text + extra)
            except TelegramError as e:
                log.warning("não consegui mandar o timelapse para %s: %s", chat_id, e)

    async def send_test(self) -> int:
        tg = self.store.config.telegram
        mons = self.monitors()
        body = "\n\n".join(self.status_text(m) for m in mons) or t(self.lang, "tg.no_printers")
        photo = next((p for p in (m.photo() for m in mons) if p), None)
        sent = 0
        for chat_id in tg.chat_ids:
            await self.send(chat_id, t(self.lang, "tg.test") + "\n\n" + body, photo=photo)
            sent += 1
        return sent

    async def close(self) -> None:
        await self.http.aclose()


def eta_text(lang: str, eta: dict) -> str:
    """Linha do tempo restante (vazia fora de impressão)."""
    left = eta.get("remaining")
    if left is None:
        return t(lang, "status.eta_calc") if eta.get("calculating") else ""
    if left < 60:
        return t(lang, "status.eta_soon")
    if not eta.get("finish_at"):
        return t(lang, "status.eta_paused", time=fmt_duration(left))
    end = time.localtime(eta["finish_at"])
    at = time.strftime("%H:%M" if end[:3] == time.localtime()[:3] else "%d/%m %H:%M", end)
    return t(lang, "status.eta", time=fmt_duration(left), at=at)


def _n(v: float | None) -> str:
    return "-" if v is None else f"{v:.0f}"


def _is_number(text: str) -> bool:
    try:
        float(text.replace(",", "."))
        return True
    except ValueError:
        return False


def _current_adjust(st, kind: str) -> float | None:
    if st is None:
        return None
    return {"nozzle": st.nozzle_target, "bed": st.bed_target, "speed": st.speed, "flow": st.flow,
            "fan": st.fan, "z": st.z_offset}.get(kind)
