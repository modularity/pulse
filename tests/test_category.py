from src.category import categorize
from src.models import Category


class TestCategorizeLabels:
    def test_bug_label_returns_bugfix(self):
        assert categorize(["bug"], "update changelog") == Category.bugfix

    def test_fix_label_returns_bugfix(self):
        assert categorize(["fix"], "update readme") == Category.bugfix

    def test_feature_label_returns_feature(self):
        assert categorize(["feature"], "release notes") == Category.feature

    def test_breaking_label_returns_breaking_change(self):
        assert categorize(["breaking"], "merge changes") == Category.breaking_change

    def test_breaking_change_label_returns_breaking_change(self):
        assert (
            categorize(["breaking-change"], "version bump") == Category.breaking_change
        )

    def test_deprecation_label_returns_deprecation(self):
        assert categorize(["deprecation"], "update docs") == Category.deprecation

    def test_deprecated_label_returns_deprecation(self):
        assert categorize(["deprecated"], "clean up code") == Category.deprecation

    def test_label_matching_is_case_insensitive_mixed(self):
        assert categorize(["Bug"], "improve logging") == Category.bugfix

    def test_label_matching_is_case_insensitive_upper(self):
        assert categorize(["BUG"], "refactor tests") == Category.bugfix

    def test_label_matching_is_case_insensitive_feature(self):
        assert categorize(["Feature"], "add configuration") == Category.feature

    def test_first_matching_label_wins(self):
        assert categorize(["bug", "feature"], "update ci") == Category.bugfix

    def test_unknown_labels_are_skipped(self):
        assert categorize(["docs", "bug"], "minor cleanup") == Category.bugfix

    def test_labels_take_priority_over_title_keywords(self):
        assert categorize(["bug"], "new feature") == Category.bugfix


class TestCategorizeTitleFallback:
    def test_title_keyword_fix_returns_bugfix(self):
        assert categorize([], "fix typo") == Category.bugfix

    def test_title_keyword_bug_returns_bugfix(self):
        assert categorize([], "bug in parser") == Category.bugfix

    def test_title_keyword_feature_returns_feature(self):
        assert categorize([], "add feature flag") == Category.feature

    def test_title_keyword_matching_is_case_insensitive(self):
        assert categorize([], "Fix Memory Leak") == Category.bugfix

    def test_no_matching_labels_or_title_returns_other(self):
        assert categorize([], "update readme") == Category.other

    def test_empty_labels_and_empty_title_returns_other(self):
        assert categorize([], "") == Category.other


class TestCategorizeReturnType:
    def test_return_type_is_category_enum(self):
        result = categorize(["feature"], "add new endpoint")
        assert isinstance(result, Category)

    def test_return_type_is_category_enum_for_fallback(self):
        result = categorize([], "breaking change in v3")
        assert isinstance(result, Category)

    def test_return_type_is_category_enum_for_other(self):
        result = categorize([], "switch to monorepo")
        assert isinstance(result, Category)


class TestCategorize:
    def test_enhancement_label_returns_feature(self):
        assert categorize(["enhancement"], "anything") == Category.feature

    def test_feature_label_returns_feature(self):
        assert categorize(["feature"], "anything") == Category.feature

    def test_bug_label_returns_bugfix(self):
        assert categorize(["bug"], "anything") == Category.bugfix

    def test_no_match_returns_other(self):
        assert categorize(["documentation"], "chore: update readme") == Category.other

    def test_label_check_is_case_insensitive(self):
        assert categorize(["Enhancement"], "anything") == Category.feature


class TestCategorizeDescription:
    def test_feat_prefix_returns_feature(self):
        assert (
            categorize([], "v1.0", description="* feat: add X\n* fix: Y")
            == Category.feature
        )

    def test_fix_prefix_majority_returns_bugfix(self):
        assert (
            categorize([], "v1.0", description="* fix: A\n* fix: B") == Category.bugfix
        )

    def test_label_wins_over_description(self):
        assert (
            categorize(["bug"], "feat: X", description="feat: ...") == Category.bugfix
        )

    def test_none_description_returns_other(self):
        assert categorize([], "v1.0", description=None) == Category.other

    def test_no_description_param_returns_other(self):
        assert categorize([], "v1.0") == Category.other

    def test_breaking_prefix_returns_breaking_change(self):
        assert (
            categorize([], "v2.0", description="breaking: remove old API")
            == Category.breaking_change
        )

    def test_most_frequent_prefix_wins(self):
        desc = "feat: add A\nfix: bug B\nfix: bug C"
        assert categorize([], "v1.0", description=desc) == Category.bugfix

    def test_tie_goes_to_first_match(self):
        desc = "feat: add A\nfix: bug B"
        assert categorize([], "v1.0", description=desc) == Category.feature

    def test_only_first_30_lines_scanned(self):
        # 30 lines of feat, then fix entries beyond the limit
        desc = "\n".join(["feat: x"] * 30 + ["fix: y"] * 10)
        assert categorize([], "v1.0", description=desc) == Category.feature

    def test_prefix_matching_is_case_insensitive(self):
        assert (
            categorize([], "v1.0", description="FEAT: add something")
            == Category.feature
        )

    def test_title_wins_over_description(self):
        assert (
            categorize([], "fix: something", description="feat: add X")
            == Category.bugfix
        )

    def test_feature_prefix_returns_feature(self):
        assert categorize([], "v1.0", description="feature: new UI") == Category.feature

    def test_bug_prefix_returns_bugfix(self):
        assert (
            categorize([], "v1.0", description="bug: null pointer exception")
            == Category.bugfix
        )

    def test_deprecate_prefix_returns_deprecation(self):
        assert (
            categorize([], "v1.0", description="deprecate: old helper")
            == Category.deprecation
        )

    def test_deprecated_prefix_returns_deprecation(self):
        assert (
            categorize([], "v1.0", description="deprecated: old helper")
            == Category.deprecation
        )

    def test_unrecognized_prefixes_return_other(self):
        assert (
            categorize([], "v1.0", description="chore: update deps\ndocs: readme")
            == Category.other
        )

    def test_empty_string_description_returns_other(self):
        assert categorize([], "v1.0", description="") == Category.other

    def test_bullet_prefixed_lines_are_matched(self):
        assert (
            categorize([], "v1.0", description="- feat: add thing") == Category.feature
        )

    def test_asterisk_prefixed_lines_are_matched(self):
        assert (
            categorize([], "v1.0", description="* feat: add thing") == Category.feature
        )

    def test_hash_prefixed_lines_are_matched(self):
        assert (
            categorize([], "v1.0", description="# feat: add thing") == Category.feature
        )
