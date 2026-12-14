"""Browser E2E for single sign-on against tools/fake-oidc (needs Playwright).

Start the fake provider and the app (see docs/development.md), then:
    python tools/check_sso.py --url http://127.0.0.1:8501
App env: OIDC_ISSUER=http://127.0.0.1:5601 OIDC_CLIENT_ID=tunerdeck-test OIDC_CLIENT_SECRET=test-secret
OIDC_BUTTON_LABEL="Test SSO" OIDC_AUTO_CREATE=true OIDC_ADMIN_GROUPS=tv-admins OIDC_ALLOWED_GROUPS=tv-admins,tv-users
"""

from __future__ import annotations

import argparse

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument("--url", required=True)
ap.add_argument("--chromium", default="/usr/bin/chromium")
args = ap.parse_args()

EXPECT = {"alice": "admin", "bob": "viewer", "carol": None}  # carol is not in an allowed group

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chromium)
    for name, role in EXPECT.items():
        page = browser.new_context(viewport={"width": 390, "height": 780}).new_page()
        page.goto(args.url + "/login")
        page.click("[data-testid=sso-button]")  # "Sign in with Test SSO"
        page.select_option("#user", name)
        page.click("#approve")
        page.wait_for_timeout(2000)
        me = page.evaluate("fetch('/api/auth/me').then(r => r.ok ? r.json() : null)")
        if role:
            assert me and me["username"] == name and me["role"] == role and me["sso"], (name, me)
        else:
            assert me is None and "group" in page.inner_text("body"), (name, page.inner_text("body"))
        print("ok", name, role or "refused")
    browser.close()
