"""Connect NICO to your email, WhatsApp and Instagram.

    python connect_accounts.py

It tests each step and tells you exactly what to fix. Nothing is sent
anywhere except to your own email provider.
"""

import getpass
import imaplib
import os
import subprocess
import sys

PROVIDERS = {
    "gmail.com": ("imap.gmail.com", "smtp.gmail.com"),
    "googlemail.com": ("imap.gmail.com", "smtp.gmail.com"),
    "yahoo.com": ("imap.mail.yahoo.com", "smtp.mail.yahoo.com"),
}


def save_env(name, value):
    """Remember a setting for next time (same way as GROQ_API_KEY)."""
    os.environ[name] = value
    if sys.platform == "win32":
        subprocess.run(["setx", name, value], capture_output=True)


def step_email():
    print("\n=== 1. EMAIL ===")
    print(
        "Gmail needs an 'app password' (your normal password won't work):\n"
        "  1. Turn on 2-Step Verification in your Google account.\n"
        "  2. In your Google account, search for 'App passwords' and create one\n"
        "     called NICO. Google shows a 16-letter password once.\n"
        "Yahoo works the same way. Outlook/Hotmail isn't supported yet."
    )
    address = os.environ.get("NICO_EMAIL", "") or input("\nYour email address (blank to skip): ").strip()
    if not address:
        print("Skipped email.")
        return
    domain = address.split("@")[-1].lower()
    imap_host, smtp_host = PROVIDERS.get(domain, (None, None))
    if not imap_host:
        imap_host = input("IMAP server (for example imap.example.com): ").strip()
        smtp_host = input("SMTP server (for example smtp.example.com): ").strip()

    password = getpass.getpass("App password (typing is hidden): ").replace(" ", "").strip()
    if not password:
        print("Skipped email.")
        return

    print("Testing the login...")
    try:
        imap = imaplib.IMAP4_SSL(imap_host, timeout=20)
        imap.login(address, password)
        imap.select("INBOX", readonly=True)
        _, data = imap.search(None, "UNSEEN")
        unread = len(data[0].split()) if data and data[0] else 0
        imap.logout()
    except imaplib.IMAP4.error as error:
        print(f"[FAIL] The server rejected the login: {error}\n"
              "       Check the app password (not your normal one) and that IMAP is on.")
        return
    except OSError as error:
        print(f"[FAIL] Couldn't reach {imap_host}: {error}")
        return

    for name, value in (
        ("NICO_EMAIL", address), ("NICO_EMAIL_PASSWORD", password),
        ("NICO_IMAP_HOST", imap_host), ("NICO_SMTP_HOST", smtp_host),
    ):
        save_env(name, value)
    print(f"[OK] Email connected. You have {unread} unread message(s).")


def step_notifications():
    print("\n=== 2. WHATSAPP and INSTAGRAM ===")
    print(
        "NICO reads the notification pop-ups Windows already shows you.\n"
        "Make sure notifications are ON for WhatsApp (Settings > System >\n"
        "Notifications), and for Chrome or Edge if you use Instagram there."
    )
    try:
        import messages

        toasts = messages.read_toasts(300)
        whatsapp = sum(1 for t in toasts if t["app"] == "WhatsApp")
        instagram = sum(1 for t in toasts if t["app"] == "Instagram")
        print(f"[OK] Notification history found: {whatsapp} WhatsApp and "
              f"{instagram} Instagram notification(s) recently.")
        if not whatsapp and not instagram:
            print("     None yet. Ask a friend to message you, then run this again.")
    except Exception as error:
        print(f"[FAIL] {error}")


def step_contacts():
    print("\n=== 3. CONTACTS ===")
    print("Add people so you can say 'send a WhatsApp to Mercy saying ...'.")
    import integrations

    integrations.load_contacts()
    while True:
        name = input("\nContact name (blank to finish): ").strip()
        if not name:
            break
        phone = input("  WhatsApp number (like 0712 345 678, blank to skip): ").strip()
        mail = input("  Email address (blank to skip): ").strip()
        try:
            print("  " + integrations.save_contact(name, phone or None, mail or None))
        except Exception as error:
            print(f"  [FAIL] {error}")
    print(f"Contacts are stored in {integrations.CONTACTS_FILE}. You can edit that file too.")


def main():
    print("NICO account setup")
    step_email()
    step_notifications()
    step_contacts()
    print(
        "\nDone. Close this window, open a NEW terminal, and start NICO.\n"
        "Try:  'check my email'   'check my WhatsApp'\n"
        "      'send a WhatsApp to <name> saying hello'"
    )


if __name__ == "__main__":
    main()
