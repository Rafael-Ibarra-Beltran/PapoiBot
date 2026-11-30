from papoibot.category import HOLD, AutoCategory, Category

JC = Category("509658", "Just Chatting")
PEAK = Category("1", "PEAK")
MC = Category("2", "Minecraft")
CHARLA = Category("509658", "Just Chatting")


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def make(current=JC, game=None, scene=None):
    clock = Clock()
    a = AutoCategory(JC, enter_s=40, exit_s=120, echo_s=90, clock=clock)
    a.twitch(current)
    assert a.observe(game, scene) is None
    return a, clock


def step(a, clock, dt, game, scene=None):
    clock.t += dt
    out = a.observe(game, scene)
    if out:
        a.applied(out)
    return out


def test_game_applies_after_enter_delay():
    a, c = make()
    assert step(a, c, 20, PEAK) is None  # primera vez que se ve
    assert step(a, c, 20, PEAK) is None  # 20 s
    assert step(a, c, 20, PEAK) == PEAK  # 40 s seguidos


def test_closing_game_waits_exit_delay_and_brief_crash_does_not_flip():
    a, c = make(current=PEAK, game=PEAK)
    assert step(a, c, 20, None) is None
    assert step(a, c, 60, None) is None
    assert step(a, c, 20, PEAK) is None  # se reinició: no pasa a Just Chatting
    assert step(a, c, 20, None) is None
    assert step(a, c, 120, None) == JC


def test_flicker_resets_enter_timer():
    a, c = make()
    step(a, c, 20, PEAK)
    step(a, c, 20, None)
    assert step(a, c, 20, PEAK) is None
    assert step(a, c, 39, PEAK) is None
    assert step(a, c, 1, PEAK) == PEAK


def test_mapped_scene_wins_immediately_and_leaving_it_is_immediate():
    a, c = make(current=PEAK, game=PEAK)
    assert step(a, c, 1, PEAK, scene=CHARLA) == CHARLA
    assert step(a, c, 1, PEAK, scene=None) == PEAK


def test_startup_category_differing_from_detection_is_respected():
    a, c = make(current=MC)  # nada abierto, pero el canal está en Minecraft
    assert step(a, c, 500, None) is None
    assert step(a, c, 20, PEAK) is None
    assert step(a, c, 40, PEAK) == PEAK  # cambió lo detectado: se levanta el bloqueo


def test_startup_with_game_open_has_no_delay():
    a, c = make(current=PEAK, game=PEAK)
    assert a.locked is None and step(a, c, 1, PEAK) is None


def test_manual_change_on_twitch_locks_until_detection_changes():
    a, c = make(current=PEAK, game=PEAK)
    c.t += 200
    assert a.twitch(MC, event=True) is True
    assert step(a, c, 20, PEAK) is None
    assert step(a, c, 1, PEAK, scene=CHARLA) == CHARLA  # la escena también cuenta como cambio


def test_own_write_is_not_a_manual_change_even_if_poll_is_stale():
    a, c = make()
    step(a, c, 20, PEAK)
    step(a, c, 20, PEAK)
    assert step(a, c, 20, PEAK) == PEAK
    assert a.twitch(JC) is False  # lectura atrasada
    assert a.twitch(PEAK, event=True) is False  # eco de nuestro cambio
    assert a.current == PEAK and a.locked is None
    assert step(a, c, 20, PEAK) is None


def test_stale_poll_after_echo_window_counts_as_manual():
    a, c = make()
    for _ in range(3):
        step(a, c, 20, PEAK)
    c.t += 100
    assert a.twitch(JC) is True and a.locked == PEAK


def test_manual_command_locks_and_auto_releases():
    a, c = make(current=PEAK, game=PEAK)
    a.manual(MC)
    assert step(a, c, 20, PEAK) is None
    a.release()
    assert step(a, c, 1, PEAK) == PEAK


def test_manual_to_what_was_expected_does_not_lock():
    a, c = make(current=MC)  # bloqueado al arrancar
    assert a.locked == JC
    c.t += 200
    assert a.twitch(JC, event=True) is False and a.locked is None


def test_game_open_at_startup_replaces_leftover_category():
    a = AutoCategory(JC, enter_s=40, exit_s=120)
    a.twitch(MC)  # quedó del último stream
    assert a.observe(PEAK, None) == PEAK and a.locked is None


def test_mapped_scene_at_startup_replaces_leftover_category():
    a = AutoCategory(JC, enter_s=40, exit_s=120)
    a.twitch(MC)
    assert a.observe(None, CHARLA) == CHARLA and a.locked is None


def test_game_without_twitch_category_at_startup_keeps_current():
    a = AutoCategory(JC, enter_s=40, exit_s=120)
    a.twitch(MC)
    assert a.observe(HOLD, None) is None and a.locked is None


def test_game_without_twitch_category_changes_nothing():
    a, c = make(current=JC)
    for _ in range(5):
        assert step(a, c, 20, HOLD) is None
    assert step(a, c, 1, HOLD, scene=CHARLA) is None  # Just Chatting ya está puesta


def test_channel_without_category_is_not_a_manual_choice():
    a = AutoCategory(JC, enter_s=40, exit_s=120)
    a.twitch(Category("", ""))
    assert a.observe(None, None) == JC and a.locked is None


def test_no_action_before_knowing_twitch():
    a = AutoCategory(JC, enter_s=40, exit_s=120)
    assert a.observe(PEAK, None) is None
