import json

import yaml

from hushgrid.cli import main

from .conftest import base_dict


def write_site(tmp_path):
    d = base_dict(
        name="cli-site",
        time={"step_h": 1, "horizon_h": 12},
        generators=[{"id": "G", "count": 2, "rated_kw": 60,
                     "fuel_curve": {"points": [[0.25, 7.5], [1.0, 15.0]]}}],
        load={"profile": {"constant": 40}},
        battery={"energy_kwh": 150, "power_kw": 80, "soc_initial": 0.6},
        threat={"states": {"low": {}, "emcon": {"weight": 5, "silent": True}},
                "windows": [{"start_h": 4, "duration_h": 2, "state": "emcon"}]},
        reserve={"enabled": True, "hours": 1},
    )
    p = tmp_path / "site.yaml"
    p.write_text(yaml.safe_dump(d))
    return p


def test_run_writes_json_csv_and_markdown(tmp_path, capsys):
    site = write_site(tmp_path)
    out = tmp_path / "out"
    assert main(["run", str(site), "--out", str(out), "--lambda", "1"]) == 0
    data = json.loads((out / "cli-site.run.json").read_text())
    assert data["metrics"]["silent_violation_h"] == 0
    assert (out / "cli-site.schedule.csv").read_text().startswith("t,time_h,hour,mode")
    assert "not a detection model" in (out / "cli-site.run.md").read_text()
    assert "Exposure index" in capsys.readouterr().out


def test_run_mpc_and_allowed_modes(tmp_path):
    site = write_site(tmp_path)
    out = tmp_path / "o"
    assert main(["run", str(site), "--out", str(out), "--mpc", "--horizon-h", "6",
                 "--allowed-modes", "G1+BESS,BESS"]) == 0
    data = json.loads((out / "cli-site.run.json").read_text())
    assert set(data["modes_used"]) <= {"G1+BESS", "BESS"}


def test_baseline_and_pareto(tmp_path):
    site = write_site(tmp_path)
    out = tmp_path / "b"
    assert main(["baseline", str(site), "--out", str(out)]) == 0
    rows = (out / "cli-site.baseline.csv").read_text().splitlines()
    methods = [r.split(",")[0] for r in rows[1:]]
    assert {"sandia_dlc", "call_6h", "load_following", "milp"} <= set(methods)
    assert main(["pareto", str(site), "--out", str(out), "--lambdas", "0,5",
                 "--reserve-hours", "0,2"]) == 0
    pts = json.loads((out / "cli-site.pareto.json").read_text())["points"]
    assert len(pts) == 4
    assert any(p["pareto"] for p in pts)


def test_modes_command_prints_faultline_style_table(tmp_path, capsys):
    site = write_site(tmp_path)
    assert main(["modes", str(site)]) == 0
    table = yaml.safe_load(capsys.readouterr().out)["modes"]
    assert {"id": "BESS", "sources": ["BESS"]} in table
    assert {"id": "G1+G2+BESS", "sources": ["G1", "G2", "BESS"]} in table


def test_bad_input_exits_2(tmp_path, capsys):
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(base_dict(schema_version="9")))
    assert main(["run", str(p), "--out", str(tmp_path)]) == 2
    assert "schema_version" in capsys.readouterr().err
