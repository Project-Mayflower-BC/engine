import pytest

from mayflower_engine import GameSettings, SettingsError


def test_defaults_are_base_four_player():
    s = GameSettings()
    assert (s.num_players, s.vp_to_win, s.discard_limit, s.friendly_robber) == (4, 10, 7, False)


def test_presets():
    assert GameSettings.one_v_one().num_players == 2
    assert GameSettings.one_v_one().vp_to_win == 15
    assert GameSettings.one_v_one(vp_to_win=21).vp_to_win == 21
    duel = GameSettings.one_v_one()
    assert (duel.discard_limit, duel.friendly_robber, duel.friendly_robber_vp, duel.dice_mode) == (9, True, 2, "balanced")
    assert GameSettings.colonist_ranked().dice_mode == "balanced"


def test_round_trip_and_hash():
    s = GameSettings(vp_to_win=12, expansions=frozenset({"seafarers"}), options={"islands": 3})
    assert GameSettings.from_dict(s.to_dict()) == s
    assert hash(GameSettings.from_dict(s.to_dict())) == hash(s)
    assert s.with_(vp_to_win=13).vp_to_win == 13


@pytest.mark.parametrize("bad", [{"num_players": 0}, {"vp_to_win": 0}, {"discard_limit": -1}, {"max_turns": 0}])
def test_rejects_impossible_values(bad):
    with pytest.raises(SettingsError):
        GameSettings(**bad)


def test_unknown_keys_rejected():
    with pytest.raises(SettingsError):
        GameSettings.from_dict({"vp": 10})


def test_require_supported():
    GameSettings().require_supported(player_counts=(4,))
    with pytest.raises(SettingsError):
        GameSettings.one_v_one().require_supported(player_counts=(4,), expansions=frozenset({"1v1"}))
    with pytest.raises(SettingsError):
        GameSettings(expansions=frozenset({"seafarers"})).require_supported(player_counts=(4,))
    with pytest.raises(SettingsError):
        GameSettings(dice_mode="balanced").require_supported(player_counts=(4,))


def test_for_training_hides_bank_counts_and_keeps_the_rest():
    base = GameSettings.one_v_one()
    trained = base.for_training()
    assert trained.hide_bank_cards and not base.hide_bank_cards
    assert trained.with_(hide_bank_cards=False) == base
