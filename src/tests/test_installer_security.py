from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def test_installer_does_not_ship_a_known_admin_credential():
    installer = (REPOSITORY_ROOT / "INSTALL.sh").read_text(encoding="utf-8")
    install_docs = (REPOSITORY_ROOT / "docs" / "INSTALL.md").read_text(encoding="utf-8")

    assert "CTFOJadmin" not in installer
    assert "admin:CTFOJadmin" not in install_docs
    assert "TOPSOJ_ADMIN_PASSWORD" in installer
    assert "generate_password_hash" in installer
