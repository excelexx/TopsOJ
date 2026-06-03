from helpers import is_safe_next_url


def test_safe_relative_paths_allowed():
    assert is_safe_next_url('/settings') is True
    assert is_safe_next_url('/problems?page=2') is True


def test_open_redirects_blocked():
    assert is_safe_next_url('//evil.com') is False        # protocol-relative
    assert is_safe_next_url('/\\evil.com') is False       # backslash bypass
    assert is_safe_next_url('https://evil.com') is False  # absolute
    assert is_safe_next_url('javascript:alert(1)') is False
    assert is_safe_next_url('settings') is False          # no leading slash
    assert is_safe_next_url('') is False
    assert is_safe_next_url(None) is False
