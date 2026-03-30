import pytest

from src.actions.rules import recommend_actions
from src.models import Category, Priority


class TestRecommendActions:
    def test_breaking_change_urgent_returns_two_actions(self):
        result = recommend_actions(Category.breaking_change, Priority.urgent)
        assert len(result) == 2
        assert all(isinstance(s, str) and s for s in result)

    def test_breaking_change_act_returns_actions(self):
        result = recommend_actions(Category.breaking_change, Priority.act)
        assert len(result) > 0

    def test_deprecation_act_returns_actions(self):
        result = recommend_actions(Category.deprecation, Priority.act)
        assert len(result) > 0

    def test_feature_review_returns_actions(self):
        result = recommend_actions(Category.feature, Priority.review)
        assert len(result) > 0

    def test_bugfix_review_returns_actions(self):
        result = recommend_actions(Category.bugfix, Priority.review)
        assert len(result) > 0

    @pytest.mark.parametrize("category", list(Category))
    def test_ignore_always_returns_empty(self, category: Category):
        result = recommend_actions(category, Priority.ignore)
        assert result == []

    def test_other_review_returns_empty(self):
        result = recommend_actions(Category.other, Priority.review)
        assert result == []

    def test_returns_copy_not_reference(self):
        result1 = recommend_actions(Category.breaking_change, Priority.urgent)
        result1.append("mutated")
        result2 = recommend_actions(Category.breaking_change, Priority.urgent)
        assert "mutated" not in result2
