#!/usr/bin/env python3
"""Generate a Spotify OAuth 2.0 refresh_token for Release Radar (stdlib only).

Redirect URI to register in the Spotify dashboard: http://127.0.0.1:3000/callback
NEVER commit the printed refresh_token to git.
"""
import base64
import getpass
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

HOST, PORT = "127.0.0.1", 3000
REDIRECT_URI = f"http://{HOST}:{PORT}/callback"
SCOPES = "user-follow-read user-top-read"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"

result = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        q = urllib.parse.parse_qs(url.query)
        result["code"] = q.get("code", [None])[0]
        result["error"] = q.get("error", [None])[0]
        result["state"] = q.get("state", [None])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Authorization received. You can close this tab.")

    def log_message(self, *args):
        pass


def get_cred(name):
    return os.environ.get(name) or getpass.getpass(f"{name}: ").strip()


def main():
    client_id = get_cred("SPOTIFY_CLIENT_ID")
    client_secret = get_cred("SPOTIFY_CLIENT_SECRET")
    if not client_id or not client_secret:
        sys.exit("Client ID and secret are required.")

    state = secrets.token_urlsafe(16)
    params = urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code",
        "redirect_uri": REDIRECT_URI, "scope": SCOPES, "state": state,
    })
    auth = f"{AUTH_URL}?{params}"
    server = HTTPServer((HOST, PORT), Handler)
    print(f"Open this URL if the browser doesn't launch:\n\n{auth}\n")
    webbrowser.open(auth)
    print(f"Waiting for callback on {REDIRECT_URI} ...")
    while "code" not in result:
        server.handle_request()
    server.server_close()

    if result.get("error") or not result.get("code"):
        sys.exit(f"Authorization failed: {result.get('error')}")
    if result.get("state") != state:
        sys.exit("State mismatch; aborting.")

    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    body = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "code": result["code"], "redirect_uri": REDIRECT_URI,
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, headers={
        "Authorization": f"Basic {basic}",
        "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            tok = json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"Token exchange failed: {e.code} {e.read().decode()}")

    refresh = tok.get("refresh_token")
    if not refresh:
        sys.exit("No refresh_token in response.")

    print("\n=== SUCCESS ===")
    print(f"refresh_token: {refresh}\n")
    print("Next: save to SSM (replace <profile> and <env>, e.g. prod):\n")
    base = "/release-radar/<env>/spotify"
    for name, val in (("client_id", client_id),
                      ("client_secret", client_secret),
                      ("refresh_token", refresh)):
        print(f"aws ssm put-parameter --profile <profile> --name {base}/{name} "
              f"--type SecureString --overwrite --value '{val}'")
    print("\nWARNING: NEVER commit these values or the refresh_token to git. "
          "Clear your shell history afterwards.")


if __name__ == "__main__":
    main()
