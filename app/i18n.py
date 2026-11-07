"""Textos da interface e das mensagens do Telegram em português (padrão) e inglês."""
from __future__ import annotations

STRINGS: dict[str, tuple[str, str]] = {
    # estados da impressora
    "state.printing": ("Imprimindo", "Printing"),
    "state.paused": ("Pausada", "Paused"),
    "state.ready": ("Pronta", "Ready"),
    "state.completed": ("Impressão concluída", "Print completed"),
    "state.busy": ("Ocupada", "Busy"),
    "state.error": ("Erro", "Error"),
    "state.unknown": ("Desconhecido", "Unknown"),
    "state.offline": ("Sem conexão", "Offline"),
    "state.unconfigured": ("Não configurada", "Not configured"),
    # quem fez a ação
    "by.panel": ("pelo painel", "from the panel"),
    "by.telegram": ("pelo Telegram", "from Telegram"),
    "by.printer": ("na impressora", "on the printer"),
    "by.ai": ("pela IA", "by the AI"),
    # eventos
    "event.started": ("▶️ {printer} · impressão iniciada: {file}", "▶️ {printer} · print started: {file}"),
    "event.paused": ("⏸️ {printer} · impressão pausada {by}: {file}", "⏸️ {printer} · print paused {by}: {file}"),
    "event.resumed": ("▶️ {printer} · impressão retomada {by}: {file}", "▶️ {printer} · print resumed {by}: {file}"),
    "event.finished": ("✅ {printer} · impressão concluída: {file}", "✅ {printer} · print finished: {file}"),
    "event.cancelled": ("⏹️ {printer} · impressão cancelada {by}: {file}", "⏹️ {printer} · print cancelled {by}: {file}"),
    "event.error": ("⚠️ {printer} · a impressora informou erro ({machine_status})",
                    "⚠️ {printer} · the printer reported an error ({machine_status})"),
    "event.offline": ("📡 {printer} · perdi a conexão: {error}", "📡 {printer} · connection lost: {error}"),
    "event.online": ("📡 {printer} · conexão restabelecida", "📡 {printer} · connection restored"),
    "event.adjusted": ("🎛️ {printer} · {setting}: {shown} {by}", "🎛️ {printer} · {setting}: {shown} {by}"),
    "adj.nozzle": ("Bico", "Nozzle"),
    "adj.bed": ("Mesa", "Bed"),
    "adj.speed": ("Velocidade", "Speed"),
    "adj.flow": ("Fluxo", "Flow"),
    "adj.fan": ("Ventoinha", "Fan"),
    "adj.z": ("Ajuste de Z", "Z adjust"),
    "event.calibration_started": ("🛠️ {printer} · {calibration} começou {by}", "🛠️ {printer} · {calibration} started {by}"),
    "event.calibrated": ("✅ {printer} · {calibration} concluída: {summary}", "✅ {printer} · {calibration} done: {summary}"),
    "event.calibration_failed": ("⚠️ {printer} · {calibration} falhou: {error}", "⚠️ {printer} · {calibration} failed: {error}"),
    "cal.leveling": ("Nivelamento da mesa", "Bed leveling"),
    "cal.pid_nozzle": ("Calibração de temperatura do bico", "Nozzle temperature tuning"),
    "cal.pid_bed": ("Calibração de temperatura da mesa", "Bed temperature tuning"),
    "cal.mesh_edit": ("Edição da malha", "Mesh edit"),
    "cal.mesh": ("Leitura da malha", "Mesh read"),
    "event.duration": ("Tempo: {duration}", "Time: {duration}"),
    "event.timelapse_ready": ("🎬 {printer} · timelapse pronto: {file} ({frames} fotos, {seconds} s de vídeo)",
                              "🎬 {printer} · timelapse ready: {file} ({frames} photos, {seconds} s of video)"),
    "event.timelapse_failed": ("⚠️ {printer} · não consegui montar o timelapse de {file}: {error}",
                               "⚠️ {printer} · couldn't build the timelapse of {file}: {error}"),
    "tg.timelapse_too_big": ("O vídeo passou de 50 MB, o limite do Telegram. Assista ou baixe pelo painel do Vigia.",
                             "The video is over 50 MB, Telegram's limit. Watch or download it from the Vigia panel."),
    "tg.timelapse_by_time": (
        "As fotos foram por tempo: a impressora não mandou as camadas. Veja Configurações › Timelapse no painel.",
        "Photos were taken by time: the printer didn't send its layers. See Settings › Timelapse in the panel."),
    # status
    "status.file": ("📄 {file}", "📄 {file}"),
    "status.progress": ("⏳ {progress}% · camada {layer}/{layers}", "⏳ {progress}% · layer {layer}/{layers}"),
    "status.progress_only": ("⏳ {progress}%", "⏳ {progress}%"),
    "status.eta": ("⏱️ Faltam ~{time} · termina às {at}", "⏱️ ~{time} left · ends at {at}"),
    "status.eta_paused": ("⏱️ Faltam ~{time} (pausada)", "⏱️ ~{time} left (paused)"),
    "status.eta_soon": ("⏱️ Termina em instantes", "⏱️ Almost done"),
    "status.eta_calc": ("⏱️ Calculando o tempo restante…", "⏱️ Estimating the time left…"),
    "status.temps": ("🌡️ Bico {nozzle}/{nozzle_target} °C · Mesa {bed}/{bed_target} °C",
                     "🌡️ Nozzle {nozzle}/{nozzle_target} °C · Bed {bed}/{bed_target} °C"),
    # Telegram
    "tg.help": (
        "Comandos:\n/status — situação das impressoras\n/foto — foto das câmeras\n/pausar — pausa a impressão\n"
        "/retomar — retoma a impressão\n/cancelar — cancela (pede confirmação)\n/luz — liga ou desliga a luz\n\n"
        "/ajustar — muda bico, mesa, velocidade, fluxo, ventoinha ou Z durante a impressão "
        "(/ajustar bico 215, /ajustar velocidade +10, /ajustar z -0.02)\n\n"
        "Com mais de uma impressora, diga qual pelo nome ou número: /pausar ender, /status 2.",
        "Commands:\n/status — printer status\n/photo — camera snapshots\n/pause — pause the print\n"
        "/resume — resume the print\n/cancel — cancel (asks for confirmation)\n/light — toggle the light\n\n"
        "/adjust — change nozzle, bed, speed, flow, fan or Z while printing "
        "(/adjust nozzle 215, /adjust speed +10, /adjust z -0.02)\n\n"
        "With more than one printer, name it or use its number: /pause ender, /status 2.",
    ),
    "tg.paired": ("✅ Pronto! Este chat vai receber os avisos do Favo 3D Vigia.",
                  "✅ Done! This chat will receive Favo 3D Vigia alerts."),
    "tg.not_paired": (
        "🔒 Este chat ainda não está autorizado. No painel do Vigia, abra Configurações › Telegram e "
        "envie aqui o código de pareamento.",
        "🔒 This chat is not authorized yet. In the Vigia panel, open Settings › Telegram and send "
        "the pairing code here.",
    ),
    "tg.locked": ("🔒 Muitas tentativas erradas. Tente de novo mais tarde.", "🔒 Too many wrong attempts. Try again later."),
    "tg.no_photo": ("📷 Nenhuma câmera disponível.", "📷 No camera is available."),
    "cam.name": ("Câmera {n}", "Camera {n}"),
    "tg.no_photo_of": ("📷 A câmera da {printer} não está disponível.", "📷 The {printer} camera is not available."),
    "tg.no_printers": ("Nenhuma impressora cadastrada ainda. Adicione em Configurações, no painel do Vigia.",
                       "No printers yet. Add one under Settings in the Vigia panel."),
    "tg.which": ("Qual impressora?", "Which printer?"),
    "tg.which_not_found": ("Não achei a impressora \"{query}\". Mande /status para ver a lista.",
                           "Couldn't find printer \"{query}\". Send /status to see the list."),
    "tg.none_pause": ("Nenhuma impressora está imprimindo.", "No printer is printing."),
    "tg.none_resume": ("Nenhuma impressora está pausada.", "No printer is paused."),
    "tg.none_cancel": ("Nenhuma impressão em andamento.", "No print in progress."),
    "tg.none_light": ("Nenhuma impressora com luz controlável está conectada.", "No printer with a controllable light is online."),
    "tg.cancel_confirm": ("{printer}: cancelar a impressão de {file}? Isso não tem volta.",
                          "{printer}: cancel printing {file}? This cannot be undone."),
    "tg.done": ("{printer}: comando enviado.", "{printer}: command sent."),
    "tg.kept": ("Ok, nada foi cancelado.", "Ok, nothing was cancelled."),
    "tg.failed": ("❌ {printer}: {error}", "❌ {printer}: {error}"),
    "tg.test": ("🐝 Teste do Favo 3D Vigia: os avisos estão chegando.", "🐝 Favo 3D Vigia test: alerts are working."),
    "tg.unknown": ("Não conheço esse comando. Mande /ajuda.", "Unknown command. Send /help."),
    "tg.adjusted": ("🎛️ {printer} · {setting}: {shown}", "🎛️ {printer} · {setting}: {shown}"),
    "tg.adjust_usage": (
        "Use: /ajustar [impressora] <bico|mesa|velocidade|fluxo|ventoinha|z> <valor>\n"
        "Exemplos: /ajustar bico 215 · /ajustar ender velocidade +10 · /ajustar z -0.02\n"
        "Com + ou − o valor soma ao atual; sem sinal, é o valor final.",
        "Use: /adjust [printer] <nozzle|bed|speed|flow|fan|z> <value>\n"
        "Examples: /adjust nozzle 215 · /adjust ender speed +10 · /adjust z -0.02\n"
        "With + or − the value is added to the current one; without a sign it is the final value.",
    ),
    "tg.none_adjust": ("Nenhuma impressora imprimindo aceita esse ajuste.",
                       "No printing printer accepts that adjustment."),
    "tg.adjust_unknown_current": ("não sei o valor atual; mande o valor final, sem + ou −",
                                  "current value unknown; send the final value, without + or −"),
    "btn.pause": ("⏸️ Pausar", "⏸️ Pause"),
    "btn.resume": ("▶️ Retomar", "▶️ Resume"),
    "btn.cancel": ("⏹️ Cancelar", "⏹️ Cancel"),
    "btn.cancel_yes": ("Sim, cancelar", "Yes, cancel"),
    "btn.cancel_no": ("Não", "No"),
    "btn.photo": ("📷 Foto", "📷 Photo"),
}


def t(lang: str, key: str, **kw) -> str:
    pair = STRINGS.get(key)
    if pair is None:
        return key
    text = pair[1] if lang == "en" else pair[0]
    if kw:
        try:
            text = text.format(**{k: ("" if v is None else v) for k, v in kw.items()})
        except (KeyError, IndexError, ValueError):
            pass
    return text


def fmt_duration(seconds: float | None) -> str:
    if not seconds:
        return ""
    m = int(seconds) // 60
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}" if h else f"{m} min"
