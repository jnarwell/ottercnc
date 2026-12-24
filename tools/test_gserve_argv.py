"""gserve refuses unknown flags and answers --help before opening camera, mic or serial."""
import pytest

import gserve


@pytest.mark.parametrize("argv", [["--help"], ["-h"], ["--sim", "--help"]])
def test_help_exits_zero(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as e:
        gserve.check_argv(argv)
    assert e.value.code == 0


@pytest.mark.parametrize("argv", [["--bogus"], ["--sim", "--no-camera"], ["--prot", "8802"]])
def test_unknown_flag_stops(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as e:
        gserve.check_argv(argv)
    assert "nothing was started" in str(e.value.code)


def test_known_flags_pass() -> None:
    gserve.check_argv(["--sim", "haas", "--port", "8802", "--no-record", "--no-mic", "--haas-host", "x"])
