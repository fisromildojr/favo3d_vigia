from pytest import approx

from app.printer import base
from app.services.eta import Eta
from app.services.telegram import eta_text

P, Z = base.PRINTING, base.PAUSED


def feed(eta, points, state=P):
    """Consultas a cada 5 s, como o monitor; o progresso muda nos instantes dados."""
    last = getattr(eta, "_t_test", None)
    for now, progress in points:
        if last is not None:
            for t in range(int(last) + 5, int(now), 5):
                eta.update(t, state, eta._progress)
        eta.update(now, state, progress)
        last = now
    eta._t_test = last


def test_calculating_until_enough_was_seen():
    eta = Eta()
    feed(eta, [(0, 84), (60, 84)])
    assert eta.snapshot(60) == {"remaining": None, "finish_at": None, "calculating": True}
    feed(eta, [(100, 85), (300, 85)])   # uma mudança só: ainda não há velocidade
    assert eta.remaining(300) is None


def test_rate_from_first_change_after_restart():
    # O Vigia chegou no meio (84% pode ser 84,9): mede a partir da primeira mudança.
    eta = Eta()
    feed(eta, [(0, 84), (100, 85), (700, 86)])  # 1% a cada 600 s
    assert eta.remaining(700) == approx(14 * 600)
    snap = eta.snapshot(760)
    assert snap["remaining"] == round(14 * 600 - 60) and snap["finish_at"] == 760 + snap["remaining"]


def test_heating_does_not_count():
    eta = Eta()
    feed(eta, [(t, 0) for t in range(0, 900, 5)])        # 15 min aquecendo em 0%
    feed(eta, [(900, 1), (1200, 2), (1500, 3)])          # 1% a cada 300 s
    assert eta.remaining(1500) == approx(97 * 300)


def test_pause_freezes_and_does_not_count():
    eta = Eta()
    feed(eta, [(0, 10), (100, 11), (400, 12)])           # 300 s por %
    left = eta.remaining(400)
    feed(eta, [(400, 12), (4000, 12)], state=Z)          # 1 h pausada (consultas a cada poucos s)
    snap = eta.snapshot(4000)
    assert snap["remaining"] == round(left) and snap["finish_at"] is None
    feed(eta, [(4000, 12), (4300, 13)])
    assert eta.remaining(4300) == approx(87 * 300)               # a pausa não entrou na velocidade


def test_new_print_and_end_reset():
    eta = Eta()
    feed(eta, [(0, 50), (100, 51), (400, 52)])
    feed(eta, [(405, 1)])                                # progresso voltou: outra impressão
    assert eta.remaining(405) is None
    eta.update(420, base.READY, None)
    assert eta.snapshot(420) == {"remaining": None, "finish_at": None, "calculating": False}


def test_long_gap_measures_again():
    eta = Eta()
    feed(eta, [(0, 50), (100, 51), (400, 52)])
    eta._t_test = None                                   # 26 min sem consulta
    feed(eta, [(2000, 60)])
    assert eta.remaining(2000) is None
    feed(eta, [(2300, 61)])
    assert eta.remaining(2300) == approx(39 * 300)


def test_never_negative():
    eta = Eta()
    feed(eta, [(0, 98), (100, 99), (400, 100)])
    assert eta.remaining(99999) == 0


def test_eta_text():
    assert eta_text("pt", {"remaining": None, "calculating": True}).startswith("⏱️ Calculando")
    assert eta_text("pt", {"remaining": None, "calculating": False}) == ""
    assert eta_text("pt", {"remaining": 30, "finish_at": 1}) == "⏱️ Termina em instantes"
    assert eta_text("pt", {"remaining": 4800, "finish_at": None}) == "⏱️ Faltam ~1h20 (pausada)"
    import time
    now = time.time()
    text = eta_text("en", {"remaining": 600, "finish_at": now + 600})
    assert text == "⏱️ ~10 min left · ends at " + time.strftime("%H:%M", time.localtime(now + 600)) \
        or "/" in text  # perto da meia-noite sai com a data
