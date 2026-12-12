import unittest

from analysis.routing import Tier, estimate_tokens, tier_for


class TierTest(unittest.TestCase):
    def test_the_prompt_size_picks_the_tier(self):
        self.assertEqual(tier_for(900, 1), Tier.SMALL)
        self.assertEqual(tier_for(3_000, 3), Tier.MEDIUM)
        self.assertEqual(tier_for(9_000, 1), Tier.LARGE)

    def test_level_5_needs_the_large_tier_unless_the_prompt_is_small(self):
        self.assertEqual(tier_for(3_000, 5), Tier.LARGE)
        self.assertEqual(tier_for(900, 5), Tier.SMALL)  # a function with nothing under it

    def test_tokens_are_about_four_characters(self):
        self.assertEqual(estimate_tokens("abcd" * 10, "ab" * 10), 16)
