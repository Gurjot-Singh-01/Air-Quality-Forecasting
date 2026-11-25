"""The one prerequisite the suite may skip on -- and who is allowed to skip.

A skip is a promise that the test could not run, not a way to turn a red suite
green. Two promises are kept honest here: the helper reports the right reason, and
the leakage tests never ask for the cleaned layer at all, so a missing layer can
never explain a green leakage result.
"""

from __future__ import annotations

import inspect

from conftest import CLEANED_LAYER_REASON, cleaned_layer_present

README_COMMAND = "python -m airquality clean"


def test_a_temporary_config_has_no_cleaned_layer(temp_config):
    assert cleaned_layer_present(temp_config) is False


def test_the_synthetic_layer_counts_as_the_cleaned_layer(synthetic_layer):
    assert cleaned_layer_present(synthetic_layer) is True


def test_the_skip_message_names_the_prerequisite():
    assert "cleaned layer" in CLEANED_LAYER_REASON
    assert README_COMMAND in CLEANED_LAYER_REASON


def test_the_leakage_tests_never_need_the_cleaned_layer():
    """The teeth of the suite must run where there is no data to leak from."""
    import test_leakage
    import test_splits

    for module in (test_leakage, test_splits):
        function = module.test_no_training_target_falls_inside_the_test_window
        assert "cleaned_layer" not in inspect.signature(function).parameters
        assert "read_interim_series" not in inspect.getsource(function)
