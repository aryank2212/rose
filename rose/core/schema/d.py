"""Settings for the intruder alert, the walk-away lock and the emergency phrase."""

SCHEMA = {
    "intruder": {
        "on": (bool, True, "Ping your phone on Telegram when someone types a wrong password on this laptop."),
        "only_when_locked": (bool, True, "Only count wrong passwords while the screen is locked."),
        "cooldown_seconds": (int, 60, "At most one alert this often; extra tries are counted in the next one."),
    },
    "walkaway": {
        "on": (bool, False, "Lock the laptop when your phone's Bluetooth goes out of range."),
        "phone_mac": (str, "", "Bluetooth address of your phone, like AA:BB:CC:DD:EE:FF. Empty means off."),
        "grace_seconds": (int, 20, "How long the phone may be missing before the laptop locks."),
        "min_rssi": (int, 0, "Treat the phone as gone when its signal is weaker than this (like -80). 0 ignores "
                             "signal strength and only uses whether it is connected."),
        "poll_seconds": (int, 5, "How often Rose checks for the phone."),
    },
    "emergency": {
        "phrase": (str, "red alert protocol", "Saying exactly this asks to send your location to your emergency "
                                              "contact (one yes needed)."),
        "fixed_place": (str, "", "Send this place instead of looking up your location (an address, or lat,lon)."),
    },
}
