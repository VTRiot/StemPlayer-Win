"""機能を開け閉めする口 app/features.py の試験（P2-2 B2a）。窓も ffmpeg も出さない。"""
from __future__ import annotations

from app import features
from app.features import Answer, FeatureGate


def test_default_policy_opens_every_known_feature():
    g = FeatureGate()
    assert g.ask(features.EXPORT) == Answer(True, None)
    assert g.snapshot() == {features.EXPORT: {"open": True, "reason": None}}


def test_snapshot_lists_every_known_feature():
    assert set(FeatureGate().snapshot()) == set(features.KNOWN)


def test_unknown_name_is_closed_even_when_the_policy_opens_everything():
    assert FeatureGate().ask("no_such_feature") == Answer(False, features.REASON_UNKNOWN)


def test_closed_policy_answers_locked_and_snapshot_shows_it():
    g = FeatureGate(lambda name: Answer(False))
    assert g.ask(features.EXPORT) == Answer(False, features.REASON_LOCKED)
    assert g.snapshot()[features.EXPORT] == {"open": False, "reason": features.REASON_LOCKED}


def test_policy_reason_is_kept_when_it_gives_one():
    g = FeatureGate(lambda name: Answer(False, "trial_over"))
    assert g.ask(features.EXPORT).reason == "trial_over"


def test_broken_policy_closes_the_feature_instead_of_opening_it():
    def boom(name):  # noqa: ANN001, ANN202
        raise RuntimeError("policy failed")

    assert FeatureGate(boom).ask(features.EXPORT) == Answer(False, features.REASON_LOCKED)
    assert FeatureGate(lambda name: True).ask(features.EXPORT) == Answer(False, features.REASON_LOCKED)  # 形が違う答え


def test_names_match_the_contract():
    """計画 2-2 節の約束の名前（段の間の契約。画面の芯の試験が突き合わせる）。"""
    assert features.EXPORT == "export"
    assert features.REASON_LOCKED == "locked"
    assert features.REASON_UNKNOWN == "unknown_feature"
