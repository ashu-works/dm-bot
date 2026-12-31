# Ashu Asks DM bot: someone comments GUIDE on a reel, they get that reel's own guide by DM.
# guides.json says which hashtag in a caption gets which guide, so this file never needs changing.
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
LINKS = os.environ.get("GUIDE_LINKS", "").strip()  # one line for each guide: name, space, link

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


def reel_code(link):
    """Get the short code from a reel link: instagram.com/reel/ABC123/ gives ABC123."""
    match = re.search(r"/(?:reel|reels|p)/([\w-]+)", link)
    return match.group(1) if match else None


def load_guides():
    """Join each guide in guides.json with its private link."""
    with open("guides.json", encoding="utf-8") as file:
        guides = json.load(file)
    links = {}
    for line in LINKS.splitlines():
        if line.strip():
            name, _, link = line.strip().partition(" ")
            links[name] = link.strip()
    for name, guide in guides.items():
        if not links.get(name, "").startswith("https://"):
            sys.exit(f"'{name}' has no guide link. Add it to GUIDE_LINKS in GitHub Secrets.")
        guide["link"] = links[name]
    return guides


def belongs_to(post, guide):
    """True if the caption has the guide's hashtag, or the guide names this reel's link."""
    hashtags = re.findall(r"#\w+", post.get("caption", "").lower())
    if guide["hashtag"].lower() in hashtags:
        return True
    code = reel_code(guide.get("reel", ""))
    return code is not None and code == reel_code(post.get("permalink", ""))


def find_reels(guides):
    """Look through your posts, newest first, until every guide has a reel."""
    reels = []
    waiting = set(guides)
    params = {"fields": "id,caption,permalink,comments_count", "limit": 50}
    while waiting:
        page = call(f"{MY_ID}/media", params)
        for post in page.get("data", []):
            for name, guide in guides.items():
                if belongs_to(post, guide):
                    reels.append((post, guide))
                    waiting.discard(name)
                    break
        after = page.get("paging", {}).get("cursors", {}).get("after")
        if not after or not page.get("paging", {}).get("next"):
            break
        params["after"] = after
    for name in sorted(waiting):
        print(f"'{name}' is waiting: no reel has {guides[name]['hashtag']} in its caption yet.")
    return reels


def wants_guide(comment, guide, my_name):
    """True if this comment asks for the guide and we have not answered it yet."""
    if comment.get("username") == my_name:
        return False
    written = datetime.strptime(comment["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
    if datetime.now(timezone.utc) - written > timedelta(days=6, hours=23):
        return False  # Instagram allows a DM only within 7 days
    replies = comment.get("replies", {}).get("data", [])
    if any(reply.get("username") == my_name for reply in replies):
        return False  # already answered
    word = re.escape(guide["word"])
    return bool(re.search(rf"\b{word}\b", comment.get("text", ""), re.IGNORECASE))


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
    reels = find_reels(guides)
    found = sent = failed = 0
    for post, guide in reels:
        if post.get("comments_count") == 0:
            continue
        for comment in all_comments(post["id"]):
            if not wants_guide(comment, guide, me["username"]):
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
    print(f"Reels with a guide: {len(reels)}.")
    print(f"Comments to answer: {found}. DMs sent: {sent}. Problems: {failed}.")
    if failed:
        sys.exit(1)  # GitHub then shows a red cross, so you notice


if __name__ == "__main__":
    try:
        main()
    except ApiError as error:
        sys.exit(f"Instagram said no: {error}")
