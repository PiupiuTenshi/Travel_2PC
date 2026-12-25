from pathlib import Path

from chaos_injector.harness import Harness
from travel_client.config import PROJECT_ROOT, default_variables, expand, load_config


def test_expand_replaces_known_placeholders_only():
    value = {"cmd": ["{python}", "--db", "{run_dir}/x.db", "{unknown}"]}
    out = expand(value, {"python": "py", "run_dir": "/r"})
    assert out == {"cmd": ["py", "--db", "/r/x.db", "{unknown}"]}


def test_defaults_can_use_builtin_variables(tmp_path):
    config = {"defaults": {"sv1_dir": "{project_root}/..", "active_ttl": 30}}
    variables = default_variables(config, tmp_path)
    assert variables["sv1_dir"] == f"{PROJECT_ROOT}/.."
    assert variables["active_ttl"] == "30"


def test_mock_config_builds_isolated_run_directories(tmp_path):
    harness = Harness(load_config("config/mock.json"), tmp_path)
    assert harness.db_path("airline") == tmp_path / "airline.db"
    assert str(tmp_path) in " ".join(harness.specs["coordinator"].command)
    assert harness.proxy.routes["hotel"][0] == 18102


def test_real_example_config_points_sv1_at_the_proxy(tmp_path):
    harness = Harness(load_config("config/real.example.json"), tmp_path)
    coordinator = harness.specs["coordinator"]
    assert coordinator.env["Participants__Airline"] == "http://127.0.0.1:18101/"
    assert coordinator.cwd == (PROJECT_ROOT / "..").resolve()
    airline = harness.specs["airline"]
    assert not airline.reset_db and Path(airline.db_path).is_relative_to(tmp_path)
    assert Path(airline.db_path).name == "airline.db" and Path(airline.db_path).is_absolute()
