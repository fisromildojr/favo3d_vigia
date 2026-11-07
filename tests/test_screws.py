from app.printer import profiles
from app.printer.screws import clock, height_at, tilt

ENDER_MESH = [[-0.469, -0.160, 0.138, 0.401], [-0.426, -0.183, 0.081, 0.347],
              [-0.322, -0.135, 0.069, 0.280], [-0.160, -0.068, 0.050, 0.219]]
CFG = profiles.bed_screws("creality-ender-3-v3-se")


def test_height_at_grid_points_and_between():
    area = (0, 0, 30, 30)
    mesh = [[0.0, 0.3], [0.6, 0.9]]
    assert height_at(mesh, area, 0, 0) == 0.0
    assert height_at(mesh, area, 30, 30) == 0.9
    assert abs(height_at(mesh, area, 15, 15) - 0.45) < 1e-9
    assert height_at(mesh, area, -10, -10) == 0.0   # fora da malha: usa a borda


def test_clock_format():
    assert clock(1.0) == "01:00" and clock(0.25) == "00:15" and clock(-0.79) == "00:47"


def test_tilt_on_the_real_ender_mesh():
    r = tilt(ENDER_MESH, CFG)
    by = {s["name"]: s for s in r["screws"]}
    assert r["needed"] and r["thread"] == "M4"
    assert sum(1 for s in r["screws"] if s["ref"]) == 1
    # o lado esquerdo está mais baixo: sobe; a frente direita está mais alta que a referência: baixa
    assert by["front_left"]["action"] == "raise" and by["front_left"]["clock"] == "00:47"
    assert by["back_left"]["action"] == "raise"
    assert by["front_right"]["action"] == "lower"


def test_flat_bed_needs_nothing():
    flat = [[0.01, 0.0, 0.02, 0.01]] * 4
    r = tilt(flat, CFG)
    assert not r["needed"] and all(s["action"] in ("ok", "ref") for s in r["screws"])


def test_incomplete_mesh_gives_no_suggestion():
    assert tilt([[0.1, None], [0.0, 0.0]], {**CFG, "mesh_area": [0, 0, 10, 10]}) is None
