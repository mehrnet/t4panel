#!/usr/bin/env python3
"""Exercise the scheduler control decision contract without host services."""
import t4panel_scheduler_control as control


BOTS = ("8863203143", "8973044179")


class Roster:
    def __init__(self):
        self.bots = set()

    def enabled(self, bot):
        return bot in self.bots

    def set_enabled(self, bot, enabled):
        if enabled:
            self.bots.add(bot)
        else:
            self.bots.discard(bot)
        return sorted(self.bots)


def run():
    store = Roster()
    original = (control.scheduler_running, control.check_bot_ready,
                control.wait_report, control.runner_active)
    try:
        control.scheduler_running = lambda: True
        control.check_bot_ready = lambda bot: "8.5" if bot == BOTS[0] else "8.6"
        control.wait_report = lambda _bot, _enabled: {"enabled": True, "running": False}
        control.runner_active = lambda _bot: True

        enabled = control.control("enable", BOTS[0], store)
        assert enabled == {"botId": BOTS[0], "enabled": True, "pendingDrain": False,
                           "applied": True, "phpVersion": "8.5"}
        disabled = control.control("disable", BOTS[0], store)
        assert disabled == {"botId": BOTS[0], "enabled": False, "pendingDrain": True,
                            "applied": True}
        assert store.enabled(BOTS[0]) is False

        control.wait_report = lambda _bot, _enabled: None
        unavailable = control.control("disable", BOTS[1], store)
        assert unavailable == {"botId": BOTS[1], "enabled": False, "pendingDrain": True,
                              "applied": False}
        try:
            control.control("enable", "7654321098", store)
        except ValueError:
            pass
        else:
            raise AssertionError("scheduler control accepted an unapproved bot")
    finally:
        (control.scheduler_running, control.check_bot_ready,
         control.wait_report, control.runner_active) = original


if __name__ == "__main__":
    run()
    print("scheduler enable, disable, pending drain and readiness behavior passed")
