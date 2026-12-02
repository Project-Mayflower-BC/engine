import pytest

gym = pytest.importorskip("gymnasium")
np = pytest.importorskip("numpy")

from gymnasium.utils.env_checker import check_env  # noqa: E402

from mayflower_engine import GameSettings, RandomBot  # noqa: E402
from mayflower_engine.games.toy import ToyGame  # noqa: E402
from mayflower_engine.rl import SeatEnv  # noqa: E402
from mayflower_engine.rl.toy_adapter import ToyAdapter  # noqa: E402


def make_env(penalty=None, **kw):
    settings = GameSettings(**kw)
    n = settings.num_players
    return SeatEnv(
        ToyGame(), ToyAdapter(n), settings, [RandomBot() for _ in range(n - 1)],
        learner_seat=None, illegal_action_penalty=penalty,
    )


@pytest.mark.filterwarnings("ignore:.*Box observation space.*")
def test_passes_gymnasium_checker():
    # The checker sends unmasked random actions, so use penalty mode.
    check_env(make_env(penalty=-0.01), skip_render_check=True)


@pytest.mark.parametrize("players", [2, 4, 6])
def test_masked_random_episodes(players):
    env = make_env(num_players=players, vp_to_win=8)
    rng = np.random.default_rng(0)
    for ep in range(20):
        obs, info = env.reset(seed=ep)
        assert obs.shape == env.observation_space.shape
        done = False
        steps = 0
        while not done:
            action = rng.choice(np.flatnonzero(info["action_mask"]))
            obs, reward, done, truncated, info = env.step(action)
            steps += 1
            assert steps < 10_000
        assert reward in (0.0, 1.0)


def test_reset_seed_is_reproducible():
    env = make_env()
    a = env.reset(seed=123)[0]
    b = env.reset(seed=123)[0]
    assert (a == b).all() and env.seat == make_env().reset(seed=123)[1]["seat"]


def test_illegal_action_raises():
    env = make_env()
    _, info = env.reset(seed=0)
    illegal = int(np.flatnonzero(info["action_mask"] == 0)[0])
    with pytest.raises(ValueError):
        env.step(illegal)


def test_illegal_action_penalty_leaves_state():
    env = make_env(penalty=-1.0)
    obs, info = env.reset(seed=0)
    illegal = int(np.flatnonzero(info["action_mask"] == 0)[0])
    obs2, reward, done, _, info2 = env.step(illegal)
    assert reward == -1.0 and not done and (obs == obs2).all()


def test_forced_moves_are_auto_played():
    env = make_env()
    for ep in range(5):
        _, info = env.reset(seed=ep)
        done = False
        while not done:
            assert info["action_mask"].sum() >= 2  # never asked about a single forced move
            action = int(np.flatnonzero(info["action_mask"])[0])
            _, _, done, _, info = env.step(action)
