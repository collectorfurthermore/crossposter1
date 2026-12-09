import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from crosspost import LazyBluesky, X, fits_bluesky, fits_mastodon, run


class CrosspostMediaTests(unittest.TestCase):
    def test_photo_link_is_removed_when_image_attached(self):
        post_id = "2120920808533242184"
        article = "https://thenewsground.com/serbs-for-trump-fec-reports-balkan-ties/"
        story = (
            "The FEC issued its 10th warning to the PAC behind Serbs for Trump "
            "since April 2024 over missing financial reports.\n\n"
            "The Nov. 3rd letter follows my investigation into the group:\n\n"
            "https://t.co/story https://t.co/photo"
        )
        response = {
            "data": [{
                "id": post_id,
                "author_id": "870429873621172226",
                "text": story,
                "attachments": {"media_keys": ["3_123"]},
                "entities": {
                    "urls": [
                        {"url": "https://t.co/story", "display_url": "thenewsground.com/...",
                         "expanded_url": article},
                        {"url": "https://t.co/photo", "display_url": "pic.x.com/abc123",
                         "expanded_url": f"https://x.com/ScottMStedman/status/{post_id}/photo/1"}
                    ]
                }
            }],
            "includes": {"media": [{"media_key": "3_123", "type": "photo",
                                   "url": "https://pbs.twimg.com/media/photo.jpg", "alt_text": "FEC notice"}]},
            "meta": {"result_count": 1},
        }
        with patch("crosspost.api", return_value=response):
            posts = X("ScottMStedman", "unused", uid="870429873621172226").new_posts("2120808940359524369")
        self.assertEqual(len(posts), 1)
        p = posts[0]
        self.assertIn(article, p["text"])
        self.assertNotIn("/photo/1", p["text"])
        self.assertNotIn("https://t.co/photo", p["text"])
        self.assertEqual(len(p["images"]), 1)
        self.assertTrue(fits_bluesky(p["text"]))

    def test_legacy_twitter_image_url_removed(self):
        result = {
            "data": [{
                "id": "2120920808533242184", "author_id": "870429873621172226",
                "text": "Post https://t.co/photo",
                "attachments": {"media_keys": ["3_123"]},
                "entities": {"urls": [{"url": "https://t.co/photo", "display_url": "pic.twitter.com/abc",
                                      "expanded_url": "https://twitter.com/author/status/2120920808533242184/photo/1"}]}
            }],
            "includes": {"media": [{"media_key": "3_123", "type": "photo", "url": "https://pbs.twimg.com/media/x.jpg"}]},
            "meta": {}
        }
        with patch("crosspost.api", return_value=result):
            p = X("ScottMStedman", "unused", uid="870429873621172226").new_posts("1")[0]
        self.assertEqual(p["text"], "Post")

    def test_bluesky_character_limit(self):
        self.assertTrue(fits_bluesky("a" * 300))
        self.assertFalse(fits_bluesky("a" * 301))
        self.assertTrue(fits_bluesky("👨‍👩‍👧‍👦" * 100))
        self.assertFalse(fits_bluesky("👨‍👩‍👧‍👦" * 300))

    def test_mastodon_character_limit(self):
        self.assertTrue(fits_mastodon("x" * 500))
        self.assertFalse(fits_mastodon("x" * 501))


class CrosspostPublishingTests(unittest.TestCase):
    def test_no_bluesky_login_on_empty_feed(self):
        x = Mock()
        x.user_id.return_value = "77"
        x.new_posts.return_value = []
        state = {"initialized": True, "last_seen_id": "1", "x_user_id": "77", "posts": {}}
        lazy = LazyBluesky("example.bsky.social", "unused")
        with tempfile.TemporaryDirectory() as temp, \
             patch("crosspost.STATE", Path(temp) / "state.json"), \
             patch("crosspost.Bluesky") as publisher:
            run(x, lazy, Mock(), state)
        publisher.assert_not_called()

    def test_mastodon_checkpoint_survives_bluesky_failure(self):
        x = Mock()
        x.user_id.return_value = "77"
        x.new_posts.return_value = [{
            "id": "2", "text": "A new original post", "images": [],
            "parent": None, "reply_user": None, "repost": False, "quote": False,
        }]
        mastodon = Mock()
        mastodon.publish.return_value = {"id": "mastodon-2"}
        bluesky = Mock()
        bluesky.publish.side_effect = RuntimeError("temporary Bluesky failure")
        state = {"initialized": True, "last_seen_id": "1", "x_user_id": "77", "posts": {}}
        with tempfile.TemporaryDirectory() as temp, patch("crosspost.STATE", Path(temp) / "state.json"), \
             patch("crosspost.NO_BACKLOG_BEFORE_X_ID", 0):
            with self.assertRaisesRegex(RuntimeError, "temporary Bluesky failure"):
                run(x, bluesky, mastodon, state)
            self.assertEqual(state["posts"]["2"]["mastodon"], {"id": "mastodon-2"})
            self.assertNotIn("bluesky", state["posts"]["2"])
            self.assertEqual(state["last_seen_id"], "1")
            bluesky.publish.side_effect = None
            bluesky.publish.return_value = {"uri": "at://posted", "cid": "new"}
            run(x, bluesky, mastodon, state)
            mastodon.publish.assert_called_once()
            self.assertEqual(bluesky.publish.call_count, 2)
            self.assertEqual(state["last_seen_id"], "2")




class NoBacklogTests(unittest.TestCase):
    def test_advance_checkpoint_prevents_older_posts_even_without_publication(self):
        from crosspost import NO_BACKLOG_BEFORE_X_ID
        x = Mock()
        x.user_id.return_value = "77"
        x.new_posts.return_value = []
        bluesky, mastodon = Mock(), Mock()
        state = {"initialized": True, "last_seen_id": "2130514196051955804",
                 "x_user_id": "77", "posts": {"2130514196051955804": {"mastodon": {"id": "old"}}}}
        with tempfile.TemporaryDirectory() as temp, patch("crosspost.STATE", Path(temp) / "state.json"):
            run(x, bluesky, mastodon, state)
            self.assertEqual(state["last_seen_id"], str(NO_BACKLOG_BEFORE_X_ID))
            self.assertEqual(state["posts"]["2130514196051955804"], {"mastodon": {"id": "old"}})
        x.new_posts.assert_called_once_with(str(NO_BACKLOG_BEFORE_X_ID))
        bluesky.publish.assert_not_called()
        mastodon.publish.assert_not_called()

    def test_only_new_posts_after_cutoff_publish(self):
        from crosspost import NO_BACKLOG_BEFORE_X_ID
        older = str(NO_BACKLOG_BEFORE_X_ID - 1)
        fresh = str(NO_BACKLOG_BEFORE_X_ID + 1)
        x = Mock()
        x.user_id.return_value = "77"
        x.new_posts.return_value = [
            {"id": older, "text": "Old post", "images": [], "parent": None,
             "reply_user": None, "repost": False, "quote": False},
            {"id": fresh, "text": "Fresh post", "images": [], "parent": None,
             "reply_user": None, "repost": False, "quote": False},
        ]
        state = {"initialized": True, "last_seen_id": "2130514196051955804", "x_user_id": "77", "posts": {}}
        bluesky = Mock()
        mastodon = Mock()
        mastodon.publish.return_value = {"id": "new-masto"}
        bluesky.publish.return_value = {"uri": "at://new", "cid": "new"}
        with tempfile.TemporaryDirectory() as temp, patch("crosspost.STATE", Path(temp) / "state.json"):
            run(x, bluesky, mastodon, state)
        mastodon.publish.assert_called_once()
        bluesky.publish.assert_called_once()
        self.assertEqual(mastodon.publish.call_args.args[0]["id"], fresh)
        self.assertEqual(bluesky.publish.call_args.args[0]["id"], fresh)
        self.assertEqual(state["last_seen_id"], fresh)
        self.assertNotIn(older, state["posts"])

    def test_no_backlog_cutoff_does_not_reset_newer_checkpoint(self):
        from crosspost import NO_BACKLOG_BEFORE_X_ID
        checkpoint = str(NO_BACKLOG_BEFORE_X_ID + 42)
        x = Mock()
        x.user_id.return_value = "77"
        x.new_posts.return_value = []
        state = {"initialized": True, "last_seen_id": checkpoint, "x_user_id": "77", "posts": {}}
        with tempfile.TemporaryDirectory() as temp, patch("crosspost.STATE", Path(temp) / "state.json"):
            run(x, Mock(), Mock(), state)
        self.assertEqual(state["last_seen_id"], checkpoint)
        x.new_posts.assert_called_once_with(checkpoint)


class MastodonMissingParentTests(unittest.TestCase):
    def test_404_for_missing_reply_parent_retries_standalone(self):
        from crosspost import Mastodon, APIStatusError
        mastodon = Mastodon("https://journa.host", "unused-token")
        post = {"id": "2130550000000000000", "text": "A reply", "images": []}
        parent = {"id": "117754386895156571"}
        with patch("crosspost.api", side_effect=[
            APIStatusError("POST", "journa.host", 404),
            {"id": "new-status", "url": "https://journa.host/@test/new-status"}
        ]) as api:
            result = mastodon.publish(post, parent)
        self.assertEqual(result["id"], "new-status")
        self.assertEqual(api.call_count, 2)
        first = api.call_args_list[0]
        second = api.call_args_list[1]
        self.assertIn(("in_reply_to_id", parent["id"]), first.kwargs["data"])
        self.assertFalse(any(key == "in_reply_to_id" for key, value in second.kwargs["data"]))
        self.assertEqual(first.kwargs["headers"]["Idempotency-Key"], second.kwargs["headers"]["Idempotency-Key"])

    def test_404_for_top_level_post_is_not_suppressed(self):
        from crosspost import Mastodon, APIStatusError
        mastodon = Mastodon("https://journa.host", "unused-token")
        post = {"id": "2130550000000000000", "text": "A normal post", "images": []}
        with patch("crosspost.api", side_effect=APIStatusError("POST", "journa.host", 404)) as api:
            with self.assertRaises(APIStatusError):
                mastodon.publish(post)
        api.assert_called_once()

    def test_non_404_reply_error_is_not_suppressed(self):
        from crosspost import Mastodon, APIStatusError
        mastodon = Mastodon("https://journa.host", "unused-token")
        post = {"id": "2130550000000000000", "text": "A reply", "images": []}
        with patch("crosspost.api", side_effect=APIStatusError("POST", "journa.host", 401)) as api:
            with self.assertRaises(APIStatusError):
                mastodon.publish(post, {"id": "117754386895156571"})
        api.assert_called_once()


class LinkCardIntegrationTests(unittest.TestCase):
    def test_x_extraction_preserves_link_candidate(self):
        article = "https://www.nytimes.com/2026/11/22/us/story.html"
        response = {
            "data": [{
                "id": "123", "author_id": "77", "text": "Read https://t.co/abc",
                "entities": {"urls": [{
                    "url": "https://t.co/abc",
                    "expanded_url": article,
                    "display_url": "nytimes.com/..."
                }]}
            }],
            "meta": {},
        }
        with patch("crosspost.api", return_value=response):
            post = X("tester", "unused", uid="77").new_posts("1")[0]
        self.assertEqual(post["links"], [article])
        self.assertIn(article, post["text"])

    @patch("link_preview.preview_for")
    def test_bluesky_adds_article_card_without_changing_text(self, preview):
        from crosspost import Bluesky
        from atproto import models
        article = "https://www.nytimes.com/2026/11/22/us/story.html"
        preview.return_value = {
            "uri": article, "title": "NYT investigation",
            "description": "Details from the article", "thumbnail": None,
        }
        publisher = Bluesky.__new__(Bluesky)
        publisher.client = Mock()
        publisher.client.detect_facets.return_value = []
        publisher.client.send_post.return_value = Mock(uri="at://post", cid="cid")
        post = {"text": "Details: " + article, "links": [article], "images": []}
        result = publisher.publish(post)
        self.assertEqual(result["uri"], "at://post")
        self.assertEqual(publisher.client.send_post.call_args.kwargs["text"], post["text"])
        embed = publisher.client.send_post.call_args.kwargs["embed"]
        self.assertIsInstance(embed, models.AppBskyEmbedExternal.Main)
        self.assertEqual(embed.external.uri, article)
        self.assertEqual(embed.external.title, "NYT investigation")
        publisher.client.send_images.assert_not_called()

    @patch("link_preview.preview_for")
    def test_photo_post_keeps_photo_embed(self, preview):
        from crosspost import Bluesky
        publisher = Bluesky.__new__(Bluesky)
        publisher.client = Mock()
        publisher.client.detect_facets.return_value = []
        publisher.client.send_images.return_value = Mock(uri="at://photo", cid="cid")
        post = {
            "text": "Original image post", "images": [{"url": "https://pbs.twimg.com/media/example.jpg", "alt": "Image"}],
            "links": ["https://www.nytimes.com/2026/11/22/us/story.html"],
        }
        with patch("crosspost.download_image", return_value=b"test-photo"):
            publisher.publish(post)
        preview.assert_not_called()
        publisher.client.send_images.assert_called_once()
        publisher.client.send_post.assert_not_called()

    @patch("link_preview.preview_for", return_value=None)
    def test_skipped_parent_publishes_standalone(self, preview):
        from crosspost import Bluesky
        publisher = Bluesky.__new__(Bluesky)
        publisher.client = Mock()
        publisher.client.detect_facets.return_value = []
        publisher.client.send_post.return_value = Mock(uri="at://child", cid="child-cid")
        child = {"text": "Reply to an X post skipped on Bluesky", "links": [], "images": []}
        sent = publisher.publish(child, {"skipped": "exceeds Bluesky length limit"})
        self.assertEqual(sent["uri"], "at://child")
        self.assertIsNone(publisher.client.send_post.call_args.kwargs["reply_to"])
        self.assertEqual(sent["root"], {"uri": "at://child", "cid": "child-cid"})

    @patch("link_preview.preview_for", return_value=None)
    def test_incomplete_parent_root_uses_valid_parent_as_root(self, preview):
        from crosspost import Bluesky
        publisher = Bluesky.__new__(Bluesky)
        publisher.client = Mock()
        publisher.client.detect_facets.return_value = []
        publisher.client.send_post.return_value = Mock(uri="at://child", cid="child-cid")
        post = {"text": "Second post", "links": [], "images": []}
        parent = {"uri": "at://parent", "cid": "parent-cid", "root": {"skipped": "no URI"}}
        sent = publisher.publish(post, parent)
        reply = publisher.client.send_post.call_args.kwargs["reply_to"]
        self.assertEqual(reply.root.uri, "at://parent")
        self.assertEqual(reply.root.cid, "parent-cid")
        self.assertEqual(reply.parent.uri, "at://parent")
        self.assertEqual(sent["root"], {"uri": "at://parent", "cid": "parent-cid"})

    @patch("link_preview.preview_for", return_value=None)
    def test_valid_parent_preserves_thread_root(self, preview):
        from crosspost import Bluesky
        publisher = Bluesky.__new__(Bluesky)
        publisher.client = Mock()
        publisher.client.detect_facets.return_value = []
        publisher.client.send_post.return_value = Mock(uri="at://child", cid="child-cid")
        post = {"text": "Third post", "links": [], "images": []}
        parent = {"uri": "at://parent", "cid": "parent-cid",
                  "root": {"uri": "at://root", "cid": "root-cid"}}
        sent = publisher.publish(post, parent)
        reply = publisher.client.send_post.call_args.kwargs["reply_to"]
        self.assertEqual(reply.root.uri, "at://root")
        self.assertEqual(reply.parent.uri, "at://parent")
        self.assertEqual(sent["root"], {"uri": "at://root", "cid": "root-cid"})

    @patch("link_preview.preview_for", return_value=None)
    def test_plain_post_without_preview_stays_plain(self, preview):
        from crosspost import Bluesky
        publisher = Bluesky.__new__(Bluesky)
        publisher.client = Mock()
        publisher.client.detect_facets.return_value = []
        publisher.client.send_post.return_value = Mock(uri="at://post", cid="cid")
        publisher.publish({"text": "Just text", "links": [], "images": []})
        self.assertIsNone(publisher.client.send_post.call_args.kwargs["embed"])
        preview.assert_not_called()


if __name__ == "__main__":
    unittest.main()
