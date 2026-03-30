from datetime import datetime, timezone

import pytest

from src.models import Category, ChangeEntry, Priority, SourceType
from src.priority import assign_priority


def _make_entry(
    category: Category,
    title: str = "some title",
    description: str | None = None,
) -> ChangeEntry:
    return ChangeEntry(
        repo="owner/repo",
        source_type=SourceType.release,
        title=title,
        description=description,
        category=category,
        author="author",
        timestamp=datetime.now(timezone.utc),
        url="https://github.com/owner/repo/releases/tag/v1.0",
    )


class TestAssignPriority:
    def test_breaking_change_is_urgent(self):
        entry = _make_entry(Category.breaking_change)
        assert assign_priority(entry) == Priority.urgent

    def test_deprecation_is_act(self):
        entry = _make_entry(Category.deprecation)
        assert assign_priority(entry) == Priority.act

    def test_feature_is_review(self):
        entry = _make_entry(Category.feature)
        assert assign_priority(entry) == Priority.review

    def test_bugfix_is_review(self):
        entry = _make_entry(Category.bugfix)
        assert assign_priority(entry) == Priority.review

    def test_other_is_ignore(self):
        entry = _make_entry(Category.other)
        assert assign_priority(entry) == Priority.ignore

    def test_security_keyword_in_title_does_not_upgrade_other(self):
        entry = _make_entry(Category.other, title="security fix for login")
        assert assign_priority(entry) == Priority.ignore

    def test_security_keyword_in_description_does_not_upgrade_other(self):
        entry = _make_entry(
            Category.other,
            title="patch release",
            description="fixes a vulnerability in the auth module",
        )
        assert assign_priority(entry) == Priority.ignore

    @pytest.mark.parametrize(
        "title,description",
        [
            ("", None),
            ("   ", ""),
            ("remove old API", "some description"),
        ],
    )
    def test_breaking_change_never_returns_ignore(
        self, title: str, description: str | None
    ):
        entry = _make_entry(
            Category.breaking_change, title=title, description=description
        )
        assert assign_priority(entry) == Priority.urgent

    def test_resource_in_title_not_urgent(self):
        entry = _make_entry(Category.other, title="Add duplicate resource detector")
        assert assign_priority(entry) == Priority.ignore

    def test_force_in_title_not_urgent(self):
        entry = _make_entry(
            Category.other, title="Removing force add of commands folder"
        )
        assert assign_priority(entry) == Priority.ignore

    def test_enforce_in_title_not_urgent(self):
        entry = _make_entry(Category.other, title="ci: Enforce required status checks")
        assert assign_priority(entry) == Priority.ignore

    def test_rce_as_standalone_word_does_not_upgrade_other(self):
        entry = _make_entry(Category.other, title="RCE via unsafe deserialization")
        assert assign_priority(entry) == Priority.ignore

    def test_rce_in_description_as_whole_word_does_not_upgrade_other(self):
        entry = _make_entry(
            Category.other,
            title="patch release",
            description="Critical RCE found in parsing module",
        )
        assert assign_priority(entry) == Priority.ignore

    def test_security_keyword_in_title_upgrades_feature_to_urgent(self):
        entry = _make_entry(Category.feature, title="security fix for login")
        assert assign_priority(entry) == Priority.urgent

    def test_security_keyword_in_description_upgrades_bugfix_to_urgent(self):
        entry = _make_entry(
            Category.bugfix,
            title="patch release",
            description="fixes a vulnerability in the auth module",
        )
        assert assign_priority(entry) == Priority.urgent

    def test_other_with_urgent_keyword_returns_ignore(self):
        entry = _make_entry(
            Category.other,
            title="feat: agnostic background task UI",
            description="Some desc with rce word in it",
        )
        assert assign_priority(entry) == Priority.ignore
