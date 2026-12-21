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

    def test_x_short_links_preserved_for_bluesky_only(self):
        from crosspost import bluesky_post
        prefix = "A" * 240 + " "
        article = "https://thenewsground.com/" + "reporting-" * 12
        short_url = "https://t.co/Article123"
        photo_url = "https://t.co/Photo123"
        post_id = "2134888278021283880"
        response = {
            "data": [{
                "id": post_id, "author_id": "77",
                "note_tweet": {"text": prefix + short_url + " " + photo_url,
                               "entities": {"urls": [
                                   {"url": short_url, "expanded_url": article},
                                   {"url": photo_url, "display_url": "pic.x.com/photo",
                                    "expanded_url": "https://x.com/user/status/" + post_id + "/photo/1"},
                               ]}},
                "attachments": {"media_keys": ["3_123"]},
            }],
            "includes": {"media": [{"media_key": "3_123", "type": "photo",
                                   "url": "https://pbs.twimg.com/media/photo.jpg"}]},
            "meta": {},
        }
        with patch("crosspost.api", return_value=response):
            post = X("tester", "unused", uid="77").new_posts("1")[0]
        self.assertEqual(post["text"], prefix + article)
        self.assertFalse(fits_bluesky(post["text"]))
        shortened = bluesky_post(post)
        self.assertEqual(shortened["text"], prefix + short_url)
        self.assertTrue(fits_bluesky(shortened["text"]))
        self.assertEqual(shortened["links"], post["links"])
        self.assertIn(article, shortened["links"])
        self.assertEqual(shortened["images"], post["images"])
        self.assertNotIn(photo_url, shortened["text"])
        self.assertEqual(post["text"], prefix + article)

    def test_shortening_only_if_necessary_and_sufficient(self):
        from crosspost import bluesky_post
        post = {"id": "1", "text": "Read https://example.com/article",
                "bluesky_short_text": "Read https://t.co/abc"}
        self.assertIs(bluesky_post(post), post)
        post = {"id": "1", "text": "a" * 301 + " https://example.com/article",
                "bluesky_short_text": "a" * 301 + " https://t.co/abc"}
        self.assertIs(bluesky_post(post), post)
        no_link = {"text": "a" * 301}
        self.assertIs(bluesky_post(no_link), no_link)

    def test_non_x_shortener_is_not_used(self):
        from crosspost import bluesky_post
        prefix = "x" * 250 + " "
        target = "https://example.com/" + "x" * 100
        response = {"data": [{"id": "2", "author_id": "77",
                    "text": prefix + "https://other.example/a",
                    "entities": {"urls": [{"url": "https://other.example/a",
                                          "expanded_url": target}]}}], "meta": {}}
        with patch("crosspost.api", return_value=response):
            post = X("tester", "unused", uid="77").new_posts("1")[0]
        self.assertIs(bluesky_post(post), post)
        self.assertEqual(post["text"], prefix + target)


class CrosspostPublishingTests(unittest.TestCase):
    def test_over_limit_link_shortens_on_bluesky_and_preserves_thread(self):
        x, bluesky, mastodon = Mock(), Mock(), Mock()
        article = "https://example.com/" + "a" * 100
        prefix = "a" * 240 + " "
        original = ReplyContextTests.tweet("2", text=prefix + article)
        original.update(links=[article], bluesky_short_text=prefix + "https://t.co/abc")
        reply = ReplyContextTests.tweet("3", parent="2", reply_to_self=True)
        x.user_id.return_value = "77"
        x.new_posts.return_value = [original, reply]
        mastodon.publish.return_value = {"id": "mast-2"}
        bluesky.publish.return_value = {"uri": "at://post", "cid": "cid"}
        state = {"initialized": True, "last_seen_id": "1", "x_user_id": "77", "posts": {}}
        with tempfile.TemporaryDirectory() as temp, \
             patch("crosspost.STATE", Path(temp) / "state.json"), \
             patch("crosspost.NO_BACKLOG_BEFORE_X_ID", 0):
            run(x, bluesky, mastodon, state)
        self.assertEqual(mastodon.publish.call_args_list[0].args[0]["text"], prefix + article)
        self.assertEqual(bluesky.publish.call_args_list[0].args[0]["text"], prefix + "https://t.co/abc")
        self.assertEqual(bluesky.publish.call_args_list[0].args[0]["links"], [article])
        self.assertEqual(bluesky.publish.call_args_list[1].args[1], state["posts"]["2"]["bluesky"])
        self.assertEqual(state["last_seen_id"], "3")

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
            with self.assertRaisesRegex(RuntimeError, "pending retry on bluesky"):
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


    def test_mastodon_outage_does_not_block_bluesky_or_lose_thread(self):
        self.check_destination_outage("mastodon")

    def test_bluesky_outage_does_not_block_mastodon_or_lose_thread(self):
        self.check_destination_outage("bluesky")

    def check_destination_outage(self, failed_name):
        from crosspost import APIRequestError
        x, bluesky, mastodon = Mock(), Mock(), Mock()
        x.user_id.return_value = "77"
        x.new_posts.return_value = [
            ReplyContextTests.tweet("2", text="Original"),
            ReplyContextTests.tweet("3", parent="2", reply_to_self=True),
            ReplyContextTests.tweet("4", quote=True),
            ReplyContextTests.tweet("5", text="Another original"),
        ]
        state = {"initialized": True, "last_seen_id": "1", "x_user_id": "77", "posts": {}}
        pubs = {"mastodon": mastodon, "bluesky": bluesky}
        healthy_name = "bluesky" if failed_name == "mastodon" else "mastodon"
        failed, healthy = pubs[failed_name], pubs[healthy_name]

        def mastodon_receipt(post, parent):
            return {"id": "mast-" + post["id"]}

        def bluesky_receipt(post, parent):
            return {"uri": "at://post-" + post["id"], "cid": "cid-" + post["id"]}

        callbacks = {"mastodon": mastodon_receipt, "bluesky": bluesky_receipt}
        healthy.publish.side_effect = callbacks[healthy_name]
        failed.publish.side_effect = APIRequestError("POST example.invalid request failed (ReadTimeout)")
        with tempfile.TemporaryDirectory() as temp, \
             patch("crosspost.STATE", Path(temp) / "state.json"), \
             patch("crosspost.NO_BACKLOG_BEFORE_X_ID", 0):
            from crosspost import load
            with self.assertRaisesRegex(RuntimeError, "pending retry on " + failed_name):
                run(x, bluesky, mastodon, state)
            self.assertEqual(state["last_seen_id"], "1")
            self.assertEqual(failed.publish.call_count, 1)
            self.assertEqual([c.args[0]["id"] for c in healthy.publish.call_args_list], ["2", "3", "5"])
            self.assertEqual(healthy.publish.call_args_list[1].args[1], state["posts"]["2"][healthy_name])
            for pid in ("2", "3", "5"):
                self.assertIn(healthy_name, state["posts"][pid])
                self.assertNotIn(failed_name, state["posts"][pid])
            self.assertNotIn("4", state["posts"])
            # Simulate a new process loading the checkpoint written to disk.
            state = load()
            failed.publish.side_effect = callbacks[failed_name]
            run(x, bluesky, mastodon, state)
            self.assertEqual(healthy.publish.call_count, 3)
            self.assertEqual([c.args[0]["id"] for c in failed.publish.call_args_list], ["2", "2", "3", "5"])
            self.assertEqual(failed.publish.call_args_list[2].args[1], state["posts"]["2"][failed_name])
            self.assertEqual(state["last_seen_id"], "5")
            self.assertNotIn("4", state["posts"])

    def test_api_errors_identify_timeouts_without_exposing_details(self):
        import requests
        from crosspost import APIRequestError, api
        with patch("crosspost.requests.request", side_effect=requests.ReadTimeout("private request details")):
            with self.assertRaisesRegex(APIRequestError, r"POST example.invalid request failed \(ReadTimeout\)") as error:
                api("POST", "https://example.invalid/statuses")
            self.assertNotIn("private request details", str(error.exception))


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
    def test_404_for_missing_reply_parent_skips_without_reposting(self):
        from crosspost import Mastodon, APIStatusError
        mastodon = Mastodon("https://journa.host", "unused-token")
        post = {"id": "2130550000000000000", "text": "A reply", "images": []}
        parent = {"id": "117754386895156571"}
        with patch("crosspost.api", side_effect=APIStatusError("POST", "journa.host", 404)) as api:
            result = mastodon.publish(post, parent)
        self.assertEqual(result, {"skipped": "Mastodon reply parent unavailable"})
        api.assert_called_once()
        self.assertIn(("in_reply_to_id", parent["id"]), api.call_args.kwargs["data"])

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


class ReplyContextTests(unittest.TestCase):
    @staticmethod
    def tweet(post_id, *, parent=None, quote=False, reply_to_self=False, text="A post"):
        return {
            "id": post_id, "text": text, "images": [], "links": [],
            "parent": parent, "reply_user": "77" if reply_to_self else None,
            "repost": False, "quote": quote,
        }

    def run_posts(self, posts, state=None):
        x, bluesky, mastodon = Mock(), Mock(), Mock()
        x.user_id.return_value = "77"
        x.new_posts.return_value = posts
        state = state or {"initialized": True, "last_seen_id": "1", "x_user_id": "77", "posts": {}}
        bluesky.publish.side_effect = [
            {"uri": f"at://post-{n}", "cid": f"cid-{n}"}
            for n in range(1, 20)
        ]
        mastodon.publish.side_effect = [
            {"id": f"mast-{n}"} for n in range(1, 20)
        ]
        with tempfile.TemporaryDirectory() as temp, \
             patch("crosspost.STATE", Path(temp) / "state.json"), \
             patch("crosspost.NO_BACKLOG_BEFORE_X_ID", 0):
            run(x, bluesky, mastodon, state)
        return state, bluesky, mastodon

    def test_replies_to_skipped_quote_are_excluded_on_both_platforms(self):
        # The quote itself is excluded, and so is the direct reply and its reply.
        posts = [
            self.tweet("2", quote=True, text="I quote another user"),
            self.tweet("3", parent="2", reply_to_self=True, text="More about my quote"),
            self.tweet("4", parent="3", reply_to_self=True, text="Even more"),
        ]
        state, bluesky, mastodon = self.run_posts(posts)
        bluesky.publish.assert_not_called()
        mastodon.publish.assert_not_called()
        self.assertEqual(state["last_seen_id"], "4")
        self.assertNotIn("2", state["posts"])
        for pid in ("3", "4"):
            self.assertIn("parent not mirrored", state["posts"][pid]["mastodon"]["skipped"])
            self.assertIn("parent not mirrored", state["posts"][pid]["bluesky"]["skipped"])

    def test_reply_to_unknown_parent_is_not_crossposted_standalone(self):
        # A quote or external reply created before the checkpoint is not in state.
        posts = [self.tweet("3", parent="2", reply_to_self=True, text="Lost context")]
        state, bluesky, mastodon = self.run_posts(posts)
        bluesky.publish.assert_not_called()
        mastodon.publish.assert_not_called()
        self.assertEqual(state["last_seen_id"], "3")

    def test_reply_with_parent_id_but_missing_reply_user_metadata_is_skipped(self):
        # Be conservative when X includes a parent but omits user metadata.
        posts = [self.tweet("3", parent="2", reply_to_self=False, text="Missing reply metadata")]
        state, bluesky, mastodon = self.run_posts(posts)
        bluesky.publish.assert_not_called()
        mastodon.publish.assert_not_called()
        self.assertEqual(state["last_seen_id"], "3")

    def test_regular_thread_preserves_reply_context(self):
        posts = [
            self.tweet("2", text="An original reporting post"),
            self.tweet("3", parent="2", reply_to_self=True, text="Followup to reporting"),
        ]
        state, bluesky, mastodon = self.run_posts(posts)
        self.assertEqual(mastodon.publish.call_count, 2)
        self.assertEqual(bluesky.publish.call_count, 2)
        mast_parent = mastodon.publish.call_args_list[1].args[1]
        blue_parent = bluesky.publish.call_args_list[1].args[1]
        self.assertEqual(mast_parent, state["posts"]["2"]["mastodon"])
        self.assertEqual(blue_parent, state["posts"]["2"]["bluesky"])
        self.assertEqual(state["last_seen_id"], "3")

    def test_parent_too_long_for_bluesky_only_mastodon_reply_is_allowed(self):
        posts = [
            self.tweet("2", text="A" * 301),  # Valid Mastodon, too long Bluesky.
            self.tweet("3", parent="2", reply_to_self=True, text="Short reply"),
        ]
        state, bluesky, mastodon = self.run_posts(posts)
        bluesky.publish.assert_not_called()
        self.assertEqual(mastodon.publish.call_count, 2)
        self.assertIn("parent not mirrored", state["posts"]["3"]["bluesky"]["skipped"])
        self.assertEqual(mastodon.publish.call_args_list[1].args[1],
                         state["posts"]["2"]["mastodon"])

    def test_quote_and_reply_are_extracted_from_x_referenced_tweets(self):
        response = {
            "data": [
                {"id": "3", "author_id": "77", "text": "A reply",
                 "in_reply_to_user_id": "77",
                 "referenced_tweets": [{"type": "replied_to", "id": "2"}]},
                {"id": "2", "author_id": "77", "text": "Quoted commentary",
                 "referenced_tweets": [{"type": "quoted", "id": "999"}]},
            ],
            "meta": {},
        }
        with patch("crosspost.api", return_value=response):
            extracted = X("scott", "unused", uid="77").new_posts("1")
        self.assertTrue(extracted[0]["quote"])
        self.assertEqual(extracted[1]["parent"], "2")
        self.assertEqual(extracted[1]["reply_user"], "77")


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
