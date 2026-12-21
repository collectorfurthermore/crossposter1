#!/usr/bin/env python3
"""Republish new original X posts to Bluesky and Mastodon.

First execution records a checkpoint without publishing historic X posts.
Never put credentials in this repository; use GitHub Actions secrets.
"""
import json
import logging
import os
import re
import sys
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

import requests

LOG = logging.getLogger("crossposter")
STATE = Path("state.json")
API = "https://api.x.com/2"
# Protect against replaying posts made before this request, on 2026-12-13
# at 21:22:15 UTC. This is the last X snowflake ID at that millisecond.
NO_BACKLOG_BEFORE_X_ID = 2132224603718680575


class APIStatusError(RuntimeError):
    """An HTTP status failure without exposing response bodies or credentials."""

    def __init__(self, method, hostname, status_code):
        super().__init__(f"{method} {hostname} returned HTTP {status_code}")
        self.status_code = status_code


class APIRequestError(RuntimeError):
    """A network or response-decoding failure with sanitized details."""


def required(key):
    value = os.environ.get(key, "").strip()
    if not value:
        raise RuntimeError("Missing " + key + " (configure a GitHub Actions secret)")
    return value


def api(method, url, **kwargs):
    try:
        r = requests.request(method, url, timeout=40, **kwargs)
        r.raise_for_status()
        return r.json()
    except requests.HTTPError as e:
        raise APIStatusError(method, urlparse(url).hostname, e.response.status_code) from e
    except (requests.RequestException, ValueError) as e:
        raise APIRequestError(
            f"{method} {urlparse(url).hostname} request failed ({type(e).__name__})"
        ) from e


def load():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"initialized": False, "last_seen_id": None, "x_user_id": None, "posts": {}}


def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(STATE)


def x_link(pid):
    return f"https://x.com/i/status/{pid}"


def fits_bluesky(text):
    """Check Bluesky's 300-grapheme and 3000 UTF-8 byte limits."""
    import regex
    return len(regex.findall(r"\X", text)) <= 300 and len(text.encode("utf-8")) <= 3000


def bluesky_post(post):
    """Keep full URLs unless X's own short links make an over-limit post fit."""
    if fits_bluesky(post["text"]):
        return post
    shortened = post.get("bluesky_short_text")
    if shortened and fits_bluesky(shortened):
        LOG.info("Using original X short links for Bluesky post %s", post["id"])
        return {**post, "text": shortened}
    return post


def fits_mastodon(text):
    """Skip posts longer than 500 characters; never truncate them."""
    return len(text) <= 500


class X:
    def __init__(self, username, token, uid=None):
        self.username = username.lstrip("@")
        self.uid = uid
        self.headers = {"Authorization": "Bearer " + token}

    def user_id(self):
        if not self.uid:
            self.uid = api("GET", f"{API}/users/by/username/{self.username}", headers=self.headers)["data"]["id"]
        return self.uid

    def new_posts(self, after=None):
        uid = self.user_id()
        params = {
            "max_results": 100 if after and after != "0" else 5,
            "exclude": "retweets",
            "tweet.fields": "author_id,created_at,entities,attachments,referenced_tweets,in_reply_to_user_id,note_tweet",
            "expansions": "attachments.media_keys",
            "media.fields": "media_key,type,url,preview_image_url,alt_text",
        }
        if after and after != "0":
            params["since_id"] = after
        found = []
        for _ in range(20):
            result = api("GET", f"{API}/users/{uid}/tweets", headers=self.headers, params=params)
            media = {m["media_key"]: m for m in result.get("includes", {}).get("media", [])}
            for p in result.get("data", []):
                if p.get("author_id") and str(p["author_id"]) != str(uid):
                    raise RuntimeError("Unexpected X author; refusing to crosspost")
                images, video = [], False
                for key in p.get("attachments", {}).get("media_keys", []):
                    m = media.get(key)
                    if not m:
                        raise RuntimeError("Missing X media metadata for " + p["id"])
                    if m["type"] == "photo":
                        if not m.get("url"):
                            raise RuntimeError("Missing image URL for " + p["id"])
                        images.append({"url": m["url"], "alt": m.get("alt_text", "")})
                    elif m["type"] in ("video", "animated_gif"):
                        video = True
                refs = p.get("referenced_tweets", [])
                parent = next((r["id"] for r in refs if r["type"] == "replied_to"), None)
                note = p.get("note_tweet") or {}
                txt = note.get("text") or p.get("text", "")
                short_txt = txt
                links = []
                for u in (note.get("entities") or p.get("entities") or {}).get("urls", []):
                    short = u.get("url", "")
                    target = u.get("unwound_url") or u.get("expanded_url") or short
                    if target.startswith(("https://", "http://")):
                        links.append(target)
                    display = u.get("display_url", "").lower()
                    parsed = urlparse(target)
                    is_native_media_link = (
                        display.startswith(("pic.twitter.com/", "pic.x.com/"))
                        or (
                            parsed.hostname in ("x.com", "www.x.com", "twitter.com", "www.twitter.com")
                            and re.search(r"/status/" + re.escape(str(p["id"])) + r"/(photo|video)/[0-9]+/?$", parsed.path, re.I)
                        )
                    )
                    if short:
                        if is_native_media_link and (images or video):
                            txt = txt.replace(short, "")
                            short_txt = short_txt.replace(short, "")
                        else:
                            txt = txt.replace(short, target)
                            # Use only genuine HTTPS t.co URLs supplied by X itself.
                            # Do not send URLs to an external shortening service.
                            if not (re.fullmatch(r"https://t\.co/[A-Za-z0-9]+", short)
                                    and target.startswith(("https://", "http://"))
                                    and len(short) < len(target)):
                                short_txt = short_txt.replace(short, target)
                txt, short_txt = txt.strip(), short_txt.strip()
                if video:
                    suffix = f"\n\nVideo: {x_link(p['id'])}"
                    txt += suffix
                    short_txt += suffix
                found.append({"id": str(p["id"]), "text": txt, "images": images, "links": links,
                              "bluesky_short_text": short_txt,
                              "parent": parent, "reply_user": p.get("in_reply_to_user_id"),
                              "repost": any(r.get("type") == "retweeted" for r in refs),
                              "quote": any(r.get("type") == "quoted" for r in refs)})
            if not after or after == "0":
                break
            token = result.get("meta", {}).get("next_token")
            if not token:
                break
            params["pagination_token"] = token
        else:
            raise RuntimeError("More than 2000 new posts; refusing to skip any")
        return sorted(found, key=lambda item: int(item["id"]))


def download_image(url):
    from PIL import Image, ImageOps
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "pbs.twimg.com":
        raise RuntimeError("Refusing image from unapproved host")
    r = requests.get(url, stream=True, timeout=40, allow_redirects=False)
    try:
        r.raise_for_status()
        chunks = bytearray()
        for chunk in r.iter_content(65536):
            chunks.extend(chunk)
            if len(chunks) > 16 * 1024 * 1024:
                raise RuntimeError("X image too large")
        with Image.open(BytesIO(chunks)) as raw:
            img = ImageOps.exif_transpose(raw)
            img.thumbnail((2000, 2000))
            if img.mode != "RGB":
                rgba = img.convert("RGBA")
                bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
                bg.alpha_composite(rgba)
                img = bg.convert("RGB")
            for size in (2000, 1400, 1000, 800):
                copy = img.copy()
                copy.thumbnail((size, size))
                for quality in (88, 75, 60, 45):
                    buf = BytesIO()
                    copy.save(buf, "JPEG", quality=quality, optimize=True)
                    if len(buf.getvalue()) <= 950000:
                        return buf.getvalue()
        raise RuntimeError("Cannot compress photo within Bluesky upload limits")
    finally:
        r.close()


class Bluesky:
    def __init__(self, handle, password):
        from atproto import Client, Request
        from httpx import Timeout

        # The SDK needs the profile DID for publishing. Allow slow profile lookups.
        self.client = Client(request=Request(timeout=Timeout(20.0)))
        self.client.login(handle, password)

    def publish(self, post, parent=None):
        from atproto import models
        text = post["text"]
        if not fits_bluesky(text):
            raise ValueError("Post exceeds Bluesky length limits")
        reply = None
        root = None
        # A parent may have been skipped on Bluesky (e.g., text too long),
        # while Mastodon successfully published it. Such state has no AT URI/CID.
        # Publish the child as a standalone Bluesky post instead of crashing
        # and blocking the entire crossposting queue.
        if isinstance(parent, dict) and parent.get("uri") and parent.get("cid"):
            root_candidate = parent.get("root")
            root = (
                root_candidate
                if isinstance(root_candidate, dict) and root_candidate.get("uri") and root_candidate.get("cid")
                else {"uri": parent["uri"], "cid": parent["cid"]}
            )
            reply = models.AppBskyFeedPost.ReplyRef(
                root=models.ComAtprotoRepoStrongRef.Main(uri=root["uri"], cid=root["cid"]),
                parent=models.ComAtprotoRepoStrongRef.Main(uri=parent["uri"], cid=parent["cid"]))
        facets = self.client.detect_facets(text)
        if post["images"]:
            photos = post["images"][:4]
            sent = self.client.send_images(
                text=text, images=[download_image(p["url"]) for p in photos],
                image_alts=[p["alt"] for p in photos],
                reply_to=reply, facets=facets)
        else:
            # Link cards are best-effort, never replace the original post text.
            from link_preview import preview_for
            embed = None
            for url in post.get("links", []):
                card = preview_for(url)
                if card is None:
                    continue
                thumb = None
                if card["thumbnail"]:
                    try:
                        thumb = self.client.upload_blob(card["thumbnail"]).blob
                    except Exception as error:
                        LOG.warning("Bluesky link thumbnail upload failed (%s); posting card without image", type(error).__name__)
                external = models.AppBskyEmbedExternal.External(
                    uri=card["uri"], title=card["title"],
                    description=card["description"], thumb=thumb)
                embed = models.AppBskyEmbedExternal.Main(external=external)
                break
            sent = self.client.send_post(text=text, reply_to=reply, facets=facets, embed=embed)
        return {"uri": sent.uri, "cid": sent.cid,
                "root": root or {"uri": sent.uri, "cid": sent.cid}}


class LazyBluesky:
    """Avoid logging in unless a new post actually needs Bluesky."""

    def __init__(self, handle, password):
        self.handle = handle
        self.password = password
        self.publisher = None

    def publish(self, post, parent=None):
        if self.publisher is None:
            self.publisher = Bluesky(self.handle, self.password)
        return self.publisher.publish(post, parent)


class Mastodon:
    def __init__(self, base_url, token):
        self.base = base_url.rstrip("/")
        if urlparse(self.base).scheme != "https":
            raise RuntimeError("MASTODON_BASE_URL must use https")
        self.auth = {"Authorization": "Bearer " + token}

    def photo(self, picture):
        r = requests.post(
            self.base + "/api/v2/media", headers=self.auth,
            files={"file": ("crosspost.jpg", download_image(picture["url"]), "image/jpeg")},
            data={"description": picture["alt"]}, timeout=60)
        try:
            r.raise_for_status()
            media_id = str(r.json()["id"])
            if r.status_code == 202:
                for _ in range(12):
                    time.sleep(5)
                    if api("GET", self.base + "/api/v1/media/" + media_id,
                           headers=self.auth).get("url"):
                        break
                else:
                    raise RuntimeError("Mastodon photo processing timed out")
            return media_id
        finally:
            r.close()

    def publish(self, post, parent=None):
        if not fits_mastodon(post["text"]):
            raise ValueError("Post exceeds Mastodon's 500-character limit")
        data = [("status", post["text"]),
                ("visibility", "public")]
        if isinstance(parent, dict) and parent.get("id"):
            data.append(("in_reply_to_id", str(parent["id"])))
        for image in post["images"][:4]:
            data.append(("media_ids[]", self.photo(image)))
        headers = {**self.auth, "Idempotency-Key": "newsground-x-" + post["id"]}
        endpoint = self.base + "/api/v1/statuses"
        try:
            r = api("POST", endpoint, headers=headers, data=data)
        except APIStatusError as error:
            if error.status_code != 404 or not any(key == "in_reply_to_id" for key, _ in data):
                raise
            # A missing/deleted parent makes this reply meaningless on Mastodon.
            # Do not retry it as a standalone post or halt the whole queue.
            LOG.warning("Mastodon reply parent unavailable (HTTP 404); skipping orphan reply")
            return {"skipped": "Mastodon reply parent unavailable"}
        return {"id": str(r["id"]), "url": r.get("url")}


def run(x, bluesky, mastodon, state):
    if state.get("x_user_id"):
        x.uid = state["x_user_id"]
    uid = x.user_id()
    if state.get("x_user_id") != uid:
        state["x_user_id"] = uid
        save(state)
    # Advance the checkpoint before polling. This intentionally discards any
    # unposted X posts from before the no-backlog cutoff, without changing
    # already-saved per-platform publication receipts.
    if state.get("initialized") and int(state.get("last_seen_id") or "0") < NO_BACKLOG_BEFORE_X_ID:
        state["last_seen_id"] = str(NO_BACKLOG_BEFORE_X_ID)
        save(state)
        LOG.info("Advanced X checkpoint to no-backlog cutoff; historical posts will not publish")
    incoming = x.new_posts(state.get("last_seen_id"))
    LOG.info("Fetched %d new X post(s) after checkpoint %s", len(incoming), state.get("last_seen_id") or "(none)")
    if not state.get("initialized"):
        state["initialized"] = True
        state["last_seen_id"] = incoming[-1]["id"] if incoming else "0"
        save(state)
        LOG.info("Initialized at %s without publishing previous posts", state["last_seen_id"])
        return
    # Stop only the failed destination for this batch. Keep the checkpoint at
    # the last fully processed prefix so unfinished posts are fetched again.
    failed_destinations = set()
    for post in incoming:
        pid = post["id"]
        if int(pid) <= int(state.get("last_seen_id") or "0"):
            continue
        if int(pid) <= NO_BACKLOG_BEFORE_X_ID:
            LOG.info("Skipping historical X post %s (no-backlog cutoff)", pid)
            if not failed_destinations:
                state["last_seen_id"] = pid
                save(state)
            continue
        if post["repost"] or post.get("quote") or (post["reply_user"] and str(post["reply_user"]) != str(uid)):
            reason = "repost" if post["repost"] else "quote post" if post.get("quote") else "reply to another account"
            LOG.info("Skipping X post %s (%s)", pid, reason)
            if not failed_destinations:
                state["last_seen_id"] = pid
                save(state)
            continue
        entry = state.setdefault("posts", {}).setdefault(pid, {})
        parent = state["posts"].get(post.get("parent"), {}) if post.get("parent") else {}

        # Quote posts and replies to other accounts are already excluded above.
        # Only mirror replies where the X parent was published on that network.
        # Otherwise a reply to a skipped quote can appear out of context.
        # A reply should never become standalone even if X omitted the
        # in_reply_to_user_id field but supplied a referenced parent ID.
        is_reply = bool(post.get("parent") or post.get("reply_user"))
        mastodon_parent = parent.get("mastodon")
        bluesky_parent = parent.get("bluesky")
        mastodon_parent_ok = isinstance(mastodon_parent, dict) and bool(mastodon_parent.get("id"))
        bluesky_parent_ok = (
            isinstance(bluesky_parent, dict)
            and bool(bluesky_parent.get("uri"))
            and bool(bluesky_parent.get("cid"))
        )

        # Process the healthy destination even if its peer is unavailable.
        # Pausing the failed destination until the next run preserves order
        # and avoids permanently skipping replies to a temporarily failed parent.
        destinations = (
            ("mastodon", mastodon, mastodon_parent, mastodon_parent_ok,
             fits_mastodon, "exceeds Mastodon 500-character limit"),
            ("bluesky", bluesky, bluesky_parent, bluesky_parent_ok,
             fits_bluesky, "exceeds Bluesky length limit"),
        )
        for name, publisher, parent_receipt, parent_ok, fits, length_reason in destinations:
            if name in entry or name in failed_destinations:
                continue
            if is_reply and not parent_ok:
                entry[name] = {"skipped": f"reply parent not mirrored on {name.title() if name == 'mastodon' else 'Bluesky'}"}
                LOG.info("Skipped X reply %s on %s (no mirrored parent)", pid, name)
            else:
                outbound = bluesky_post(post) if name == "bluesky" else post
                if not fits(outbound["text"]):
                    entry[name] = {"skipped": length_reason}
                    LOG.info("Skipped X post %s on %s (%s)", pid, name, length_reason)
                    save(state)
                    continue
                try:
                    receipt = publisher.publish(outbound, parent_receipt if is_reply else None)
                except Exception as error:
                    failed_destinations.add(name)
                    # Never log arbitrary provider response bodies or credentials.
                    detail = (str(error) if isinstance(error, (APIStatusError, APIRequestError))
                              else type(error).__name__)
                    LOG.error("%s failed for X post %s: %s; will retry next run",
                              name, pid, detail)
                    continue
                entry[name] = receipt
                if isinstance(receipt, dict) and receipt.get("skipped"):
                    LOG.info("Skipped X post %s on %s (%s)", pid, name, receipt["skipped"])
                else:
                    LOG.info("Published X post %s on %s", pid, name)
            # Persist immediately; never publish twice because the other platform failed.
            save(state)

        if not failed_destinations:
            state["last_seen_id"] = pid
            save(state)
            LOG.info("Processed X post %s for crossposting", pid)

    # Do not prune receipts for pending posts or their parents during an outage.
    if not failed_destinations and len(state["posts"]) > 2000:
        keep = sorted(state["posts"], key=int)[-2000:]
        state["posts"] = {p: state["posts"][p] for p in keep}
        save(state)
    if failed_destinations:
        raise RuntimeError("Crossposting incomplete; pending retry on "
                           + ", ".join(sorted(failed_destinations)))


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        x = X(required("X_USERNAME"), required("X_BEARER_TOKEN"),
              os.environ.get("X_USER_ID") or None)
        state = load()
        bsky = LazyBluesky(required("BLUESKY_HANDLE"), required("BLUESKY_APP_PASSWORD"))
        mast = Mastodon(required("MASTODON_BASE_URL"),
                        required("MASTODON_ACCESS_TOKEN"))
        run(x, bsky, mast, state)
        return 0
    except Exception as error:
        LOG.error("Crossposting stopped (%s): %s", type(error).__name__, str(error) or "no details provided")
        return 1


if __name__ == "__main__":
    sys.exit(main())
