# Connect Gmail + Google Calendar (one time, free, ~10 minutes)

JARVIS uses Google's official API. Your emails stay between your laptop and Google -
the sign-in token is saved only in `jarvis\data\google_token.json`.

## 1. Create a Google Cloud project
1. Go to https://console.cloud.google.com and sign in with the Gmail account JARVIS should use.
2. Top bar -> project picker -> **New Project** -> name it `JARVIS` -> **Create**. Make sure it's selected.

## 2. Turn on the two APIs
1. Search bar -> **Gmail API** -> **Enable**.
2. Search bar -> **Google Calendar API** -> **Enable**.

## 3. Consent screen
1. Menu -> **APIs & Services** -> **OAuth consent screen** (may be called **Google Auth Platform**) -> **Get started**.
2. App name `JARVIS`, support email = your email -> Audience: **External** -> contact email = yours -> **Create**.
3. **Audience** section -> **Test users** -> **Add users** -> add your own Gmail address -> **Save**.

## 4. Create the key file
1. **Clients** (or **Credentials** -> **Create credentials**) -> **OAuth client ID**.
2. Application type: **Desktop app**, name `JARVIS` -> **Create**.
3. Click **Download JSON**. Rename the file to `credentials.json` and put it in the project folder.

## 5. Sign in
Double-click `Connect Google.bat`. A browser opens:
- Choose your account.
- You'll see "Google hasn't verified this app" - that's normal for your own private app.
  Click **Continue**, tick all the boxes, and **Continue** again.
