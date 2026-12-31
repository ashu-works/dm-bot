# Ashu Asks DM bot: someone comments a word like GUIDE, they get a DM with buttons.
# The words and messages are in guides.json, so this file never needs changing.
# It uses only Python's built-in tools, so there is nothing to install.
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

PUBLIC_REPLY = "Sent! Check your DMs 📩"

# These three are private. They live in GitHub Secrets, never in this file:
# Settings, then Secrets and variables, then Actions.
TOKEN = os.environ.get("IG_TOKEN", "").strip()  # the key to your Instagram
MY_ID = os.environ.get("IG_ID", "").strip()  # your Instagram account number
LINKS = os.environ.get("GUIDE_LINKS", "").strip()  # one line for each guide: word, space, link

API = os.environ.get("IG_API", "https://graph.facebook.com/v26.0")
DRY_RUN = os.environ.get("DRY_RUN", "").lower() == "true"  # true = only show, send nothing


class ApiError(Exception):
    """Instagram said no. Keeps only its error number and reason."""


def call(path, params=None, body=None):
    """Talk to Instagram. With a body it sends something, without one it reads."""
    url = f"{API}/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        try:
            reason = json.load(error)["error"]
            text = f"{reason.get('code')}: {reason.get('message')}"
        except (ValueError, KeyError, TypeError, AttributeError):
            text = f"error {error.code}"
        # Anyone can read this project's logs, so hide long numbers such as account IDs
        raise ApiError(re.sub(r"\d{6,}", "[hidden]", text)) from None


def all_comments(post_id):
    """Read every comment on one post, page by page."""
    params = {"fields": "id,text,timestamp,username,replies{username}", "limit": 50}
    while True:
        page = call(f"{post_id}/comments", params)
        yield from page.get("data", [])
        after = page.get("paging", {}).get("cursors", {}).get("after")
        if not after or not page.get("paging", {}).get("next"):
            return
        params["after"] = after


def load_guides():
    """Join each word in guides.json with its private link."""
    with open("guides.json", encoding="utf-8") as file:
        guides = {word.lower(): guide for word, guide in json.load(file).items()}
    links = {}
    for line in LINKS.splitlines():
        if line.strip():
            word, _, link = line.strip().partition(" ")
            links[word.lower()] = link.strip()
    for word, guide in guides.items():
        if not links.get(word, "").startswith("https://"):
            sys.exit(f"The word '{word}' has no link. Add it to GUIDE_LINKS in GitHub Secrets.")
        guide["link"] = links[word]
    return guides


def find_guide(comment, guides, my_name):
    """Return the guide this comment asks for, or None if we should not answer."""
    if comment.get("username") == my_name:
        return None
    written = datetime.strptime(comment["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
    if datetime.now(timezone.utc) - written > timedelta(days=6, hours=23):
        return None  # Instagram allows a DM only within 7 days
    replies = comment.get("replies", {}).get("data", [])
    if any(reply.get("username") == my_name for reply in replies):
        return None  # already answered
    for word, guide in guides.items():
        if re.search(rf"\b{re.escape(word)}\b", comment.get("text", ""), re.IGNORECASE):
            return guide
    return None


def send_dm(comment_id, guide, my_name):
    """Send the DM with two buttons. Instagram allows one DM for each comment."""
    profile = f"https://www.instagram.com/{my_name}/"
    follow = {"type": "web_url", "url": profile, "title": "Follow me first"}
    button = {"type": "web_url", "url": guide["link"], "title": guide["button"]}
    payload = {"template_type": "button", "text": guide["message"], "buttons": [follow, button]}
    message = {"attachment": {"type": "template", "payload": payload}}
    call(f"{MY_ID}/messages", body={"recipient": {"comment_id": comment_id}, "message": message})


def main():
    for name, value in (("IG_TOKEN", TOKEN), ("IG_ID", MY_ID), ("GUIDE_LINKS", LINKS)):
        if not value:
            sys.exit(f"{name} is missing. Add it in GitHub Secrets.")
    guides = load_guides()
    me = call(MY_ID, {"fields": "username"})
    posts = call(f"{MY_ID}/media", {"fields": "id,comments_count", "limit": 50}).get("data", [])
    found = sent = failed = 0
    for post in posts:
        if post.get("comments_count") == 0:
            continue
        for comment in all_comments(post["id"]):
            guide = find_guide(comment, guides, me["username"])
            if not guide:
                continue
            found += 1
            if DRY_RUN:
                continue
            try:
                send_dm(comment["id"], guide, me["username"])
                call(f"{comment['id']}/replies", body={"message": PUBLIC_REPLY})
                sent += 1
            except ApiError as error:
                failed += 1
                print("One comment could not be answered.", error)
    if DRY_RUN:
        print("Test only: nothing was sent.")
    print(f"Posts: {len(posts)}. Comments to answer: {found}. DMs sent: {sent}. Problems: {failed}.")
    if failed:
        sys.exit(1)  # GitHub then shows a red cross, so you notice


if __name__ == "__main__":
    try:
        main()
    except ApiError as error:
        sys.exit(f"Instagram said no: {error}")
