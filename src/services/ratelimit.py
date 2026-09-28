"""Rate-limit keys and rules that do not lock out shared networks.

The old limits keyed everything by client IP and counted every request. A
contest room behind one school NAT is a single IP, so "5 logins per minute"
locked a whole room out at once and limiting had to be switched off.

These rules follow three principles:

* A logged-in user is limited as themselves (``user:<id>``), never by the IP
  they share with a classroom.
* Login and password-reset limits count *failures* only, so any number of
  people on one network can sign in successfully.
* Brute-force limits are per (IP, account). There is deliberately no
  per-account limit on its own: that would let anyone lock a victim out just by
  typing their username wrong ten times.

Per-IP ceilings remain as a backstop against scripted abuse, sized for a school
of several hundred students behind one address.
"""
from flask import request, session
from flask_limiter.util import get_remote_address

# Brute force on one account from one place: 10 wrong passwords / 15 min.
LOGIN_FAILURES_PER_ACCOUNT = "10 per 15 minutes"
# Wrong passwords from one address across all accounts (a whole school).
LOGIN_FAILURES_PER_IP = "300 per hour"
# New accounts from one address: a class signing up together is fine.
REGISTRATIONS_PER_IP = "30 per minute;300 per hour"
# Reset e-mails for one address from one place, and from one IP overall.
RESETS_PER_ACCOUNT = "5 per hour"
RESETS_PER_IP = "100 per hour"


def client_key():
    """The logged-in user, else the client IP."""
    user_id = session.get("user_id")
    if user_id:
        return f"user:{user_id}"
    return f"ip:{get_remote_address()}"


def ip_key():
    return f"ip:{get_remote_address()}"


def _account_field(*names):
    for name in names:
        value = request.form.get(name)
        if value is None and request.is_json:
            value = (request.get_json(silent=True) or {}).get(name)
        if value:
            return str(value).strip().lower()[:128]
    return ""


def login_attempt_key():
    """One account tried from one address."""
    return f"login:{get_remote_address()}:{_account_field('username', 'email')}"


def reset_attempt_key():
    return f"reset:{get_remote_address()}:{_account_field('email', 'username')}"


def failed(response):
    """Deduct only for rejected attempts (4xx); a success never counts."""
    return 400 <= response.status_code < 500
