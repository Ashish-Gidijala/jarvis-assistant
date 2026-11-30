"""One-time Google sign-in for Gmail + Calendar. Run after putting credentials.json in this folder."""
import sys
sys.path.insert(0, __import__("os").path.dirname(__file__))

from skills.google_services import credentials, CREDS_FILE, TOKEN_FILE

if not CREDS_FILE.exists():
    print(f"credentials.json not found at {CREDS_FILE}. Follow SETUP_GOOGLE.md first.")
    sys.exit(1)
print("A browser window will open. Sign in with your Google account and allow access...")
credentials(interactive=True)
print(f"Connected! Token saved to {TOKEN_FILE}")

from skills.google_services import check_email, list_events
print("\nInbox check:\n", check_email(3))
print("\nToday's calendar:\n", list_events())
