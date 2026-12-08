import pytest

from pipedash.causes import Cause, classify, fix_text


@pytest.mark.parametrize(
    "line",
    ["FAIL (schwab re-auth needed)", "SCHWAB RE-AUTH REQUIRED", "EXPIRED: Refresh token expired 4.1d ago"],
)
def test_schwab_lines(line):
    assert classify(line) is Cause.SCHWAB_AUTH


def test_quota_line():
    assert classify("QUOTA") is Cause.QUOTA


def test_dns_line():
    assert classify("getaddrinfo failed") is Cause.NETWORK


def test_timeout_line():
    assert classify("task terminated 0x41306") is Cause.TIMEOUT


@pytest.mark.parametrize("line", ["OK", "ok", "", "  "])
def test_ok_is_none(line):
    assert classify(line) is None


def test_unknown_fail_is_other():
    assert classify("FAIL | something odd happened") is Cause.OTHER


def test_classifier_never_echoes_input():
    line = r"FAIL apikey=ABC123SECRET at C:\Users\zande\repo\x.py"
    result = classify(line)
    assert isinstance(result, Cause)
    assert str(result) in {c.value for c in Cause}
    assert "ABC123SECRET" not in str(result) and "zande" not in str(result)


def test_pc_off_never_from_text():
    assert classify("PC_OFF pc off computer was off") is not Cause.PC_OFF


def test_fix_text_for_schwab_names_the_script():
    assert r"scripts\schwab_reauth.py" in fix_text(Cause.SCHWAB_AUTH)


def test_fix_text_exists_for_every_cause():
    for c in Cause:
        assert fix_text(c)
