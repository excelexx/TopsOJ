"""Unit tests for the security-critical pure helpers.

check_perm (permission gate), verify_text/verify_flag (input validation), and
is_safe_next_url (open-redirect guard) underpin authz and redirect safety
across the app, so pin their behavior directly.
"""

import pytest

from helpers import (USER_PERM, check_perm, verify_flag, verify_text,
                     is_safe_next_url)


# --- check_perm: user_perms is a set of USER_PERM ints -----------------------

def test_check_perm_matches_when_user_has_a_required_perm():
    assert check_perm(["ADMIN"], {USER_PERM["ADMIN"]})
    assert check_perm(["ADMIN", "SUPERADMIN"], {USER_PERM["ADMIN"]})


def test_check_perm_denies_without_the_perm():
    assert not check_perm(["SUPERADMIN"], {USER_PERM["ADMIN"]})
    assert not check_perm(["ADMIN"], set())


def test_check_perm_superadmin_is_not_implicitly_admin():
    # Distinct codes; holding ADMIN doesn't grant SUPERADMIN and vice-versa.
    assert not check_perm(["SUPERADMIN"], {USER_PERM["ADMIN"]})
    assert not check_perm(["ADMIN"], {USER_PERM["SUPERADMIN"]})


# --- verify_text: ^[\w-]+$ ----------------------------------------------------

@pytest.mark.parametrize("ok", ["abc", "ABC_123", "my-contest", "a_b-c1"])
def test_verify_text_accepts_word_dash(ok):
    assert verify_text(ok)


@pytest.mark.parametrize("bad", ["", "a.b", "a/b", "a b", "..", "../x", "a\nb",
                                 "a\\b", "a%2e"])
def test_verify_text_rejects_traversal_and_separators(bad):
    # The security-relevant property: no path separators or dots get through.
    assert not verify_text(bad)


def test_verify_text_word_class_is_unicode():
    # \w is unicode-aware in Python 3, so accented letters pass -- still
    # path-safe (no '/' or '.'), just broader than the ASCII-only docstring.
    assert verify_text("café")


# --- verify_flag: up to 1024 printable ASCII ---------------------------------

def test_verify_flag_accepts_printable_ascii():
    assert verify_flag("ctf{hello world}")
    assert verify_flag("")              # 0 chars allowed
    assert verify_flag("a" * 1024)


def test_verify_flag_rejects_too_long_or_nonprintable():
    assert not verify_flag("a" * 1025)
    assert not verify_flag("line\nbreak")   # newline not in [ -~]
    assert not verify_flag("trailing newline\n")
    assert not verify_flag("café")          # non-ASCII


# --- is_safe_next_url: open-redirect guard -----------------------------------

@pytest.mark.parametrize("safe", ["/", "/dashboard", "/a/b?x=1", "/p#frag"])
def test_is_safe_next_url_allows_relative_same_site(safe):
    assert is_safe_next_url(safe)


@pytest.mark.parametrize("unsafe", [
    "", None, "//evil.com", "/\\evil.com", "http://evil.com",
    "https://evil.com", "evil.com", "javascript:alert(1)"])
def test_is_safe_next_url_blocks_offsite_and_protocol_relative(unsafe):
    assert not is_safe_next_url(unsafe)
