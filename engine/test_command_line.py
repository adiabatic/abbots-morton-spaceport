"""Tests for `engine/tools/command_line.py`: how the project's command lines end."""

import pytest

from engine.pipeline.spec_load import SpecError
from engine.tools import ams_program, command_line


@pytest.mark.parametrize("status", [None, 0, 1, 2])
def test_a_command_exits_with_what_its_main_returns(status):
    with pytest.raises(SystemExit) as ended:
        command_line.end_with(lambda: status)
    assert ended.value.code == status


@pytest.mark.parametrize(
    "error",
    [
        ams_program.BuildError("the program did not build (blood exited 1):\nerror: a source is broken"),
        ams_program.StaleError("the program is not the one its sources build; run `make ams`"),
        SpecError("glyph_data/runes/qsMay.yaml", "policy", "no such stance", line=301),
    ],
)
def test_a_program_or_a_rune_that_fails_ends_a_command_on_its_own_message(error):
    def main() -> int:
        raise error

    with pytest.raises(SystemExit) as ended:
        command_line.end_with(main)
    assert ended.value.code == str(error)


def test_any_other_error_keeps_its_traceback():
    def main() -> int:
        raise KeyError("a mistake of the command's own")

    with pytest.raises(KeyError):
        command_line.end_with(main)
