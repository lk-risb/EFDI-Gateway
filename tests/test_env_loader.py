"""scripts/_env.sh: a value in a settings file is data, never a command."""
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load(tmp_path, body, probe):
    f = tmp_path / "x.env"
    f.write_text(body)
    out = subprocess.run(["bash", "-c", f'. "{ROOT}/scripts/_env.sh"; efdi_load_env "{f}"; {probe}'], capture_output=True, text=True, cwd=tmp_path)
    return out.stdout


def test_command_substitution_backtick_and_semicolon_are_not_run(tmp_path):
    body = 'A=$(touch pwned1)\nB=`touch pwned2`\nC=x; touch pwned3\n'
    out = load(tmp_path, body, 'echo "$A|$B|$C"')
    assert not list(tmp_path.glob("pwned*")), "a value was executed"
    assert out.strip() == "$(touch pwned1)|`touch pwned2`|x; touch pwned3"


def test_plain_and_quoted_values_and_comments(tmp_path):
    out = load(tmp_path, '# c\nP=1\nQ="a b"\nR=\'c d\'\nBAD KEY=1\n', 'echo "$P|$Q|$R"')
    assert out.strip() == "1|a b|c d"
