"""[archived 2026-11-07, last ran in bbeff39a] The harness test cut out of ``tests/decision/test_followups.py`` with
``eval/harness.py``. Revive: append it back to that file with the harness."""

from __future__ import annotations

import pytest


# ------------------------------------------------------------------------------------------------------------------
# the paired-run pitfall: --bot search@<c> --ablate behaviour=<x>
# ------------------------------------------------------------------------------------------------------------------

def test_ablate_behaviour_on_an_at_spec_is_refused():
    from bloonsim.eval.harness import parse_spec, variant_spec

    with pytest.raises(ValueError, match="search:default,behaviour=test_alt"):
        variant_spec("search@test_alt", "behaviour=s3_base")
    with pytest.raises(ValueError, match="both arms"):
        variant_spec("search:anytime@test_alt", "kill_finder=0,behaviour=s3_base")
    # the forms that pair: the base behaviour inside the preset, or plain search for champion 0
    v = variant_spec("search:default,behaviour=test_alt", "behaviour=s3_base")
    assert parse_spec(v)[0][1]["preset"].endswith("behaviour=s3_base")
    assert variant_spec("search", "behaviour=s3_base") == "search:default,behaviour=s3_base"
    # an @ spec with any other ablation is unchanged
    assert variant_spec("search:off@test_alt", "name=off") == "search:off,name=off@test_alt"
