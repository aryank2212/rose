"""Settings for the space corner extras: launch countdowns, satellites overhead
and the news radar."""

SCHEMA = {
    "launches": {
        "agencies": (list, ["ISRO", "SpaceX"], "Launch providers to watch (ISRO, SpaceX, Rocket Lab, ...)."),
        "cache_minutes": (int, 60, "How long launch times are kept before asking Launch Library again "
                                   "(its free tier allows about 15 requests an hour)."),
        "alerts": (bool, True, "Tell you 1 hour and 10 minutes before a watched launch."),
    },
    "satellites": {
        "groups": (list, ["visual", "stations"], "CelesTrak groups to track (visual = the brightest ones)."),
        "cache_hours": (int, 12, "How long satellite orbits (TLEs) are kept before downloading fresh ones."),
        "min_elevation": ((int, float), 10, "Only count satellites at least this many degrees above the horizon."),
    },
    "news": {
        "topics": (list, ["space", "AI", "chess"], "Topics for the news radar (space, chess, or any word for "
                                                   "Hacker News)."),
        "per_topic": (int, 3, "Headlines read per topic."),
        "cache_minutes": (int, 20, "How long headlines are kept before fetching again."),
    },
}
